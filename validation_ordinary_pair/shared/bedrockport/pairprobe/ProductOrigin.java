package bedrockport.pairprobe;

import java.io.IOException;
import java.io.InputStream;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.util.HexFormat;
import net.fabricmc.loader.api.FabricLoader;
import net.fabricmc.loader.api.metadata.ModOrigin;

final class ProductOrigin {
    private static final String MOD = "bedrock_port_generated";
    private final Path jar;
    final String hash;

    private ProductOrigin(Path jar, String hash) {
        this.jar = jar;
        this.hash = hash;
    }

    static ProductOrigin verify() {
        try {
            var path = Path.of(System.getProperty("bpt.pair.jar")).toRealPath();
            if (!Files.isRegularFile(path) || !path.getFileName().toString().endsWith(".jar"))
                throw new AssertionError("PAIR-PROBE jar-path");
            var origin = FabricLoader.getInstance().getModContainer(MOD).orElseThrow().getOrigin();
            if (origin.getKind() != ModOrigin.Kind.PATH || origin.getPaths().size() != 1 ||
                    !origin.getPaths().getFirst().toRealPath().equals(path))
                throw new AssertionError("PAIR-PROBE jar-mod-origin");
            String digest;
            try (var raw = Files.newInputStream(path)) { digest = hash(raw); }
            if (!digest.equals(System.getProperty("bpt.pair.sha")))
                throw new AssertionError("PAIR-PROBE jar-digest");
            var proof = new ProductOrigin(path, digest);
            proof.clazz(Class.forName("bedrockport.generated.GeneratedMod", false, ProductOrigin.class.getClassLoader()));
            return proof;
        } catch (Exception e) {
            throw new IllegalStateException("PAIR-PROBE jar-provenance", e);
        }
    }

    static String hash(InputStream raw) throws Exception {
        var digest = MessageDigest.getInstance("SHA-256");
        byte[] block = new byte[16384];
        for (int n; (n = raw.read(block)) != -1; ) digest.update(block, 0, n);
        return HexFormat.of().formatHex(digest.digest());
    }

    void clazz(Class<?> clazz) {
        try {
            var source = clazz.getProtectionDomain().getCodeSource();
            if (source == null || !"file".equals(source.getLocation().getProtocol()) ||
                  !Path.of(source.getLocation().toURI()).toRealPath().equals(jar))
                throw new AssertionError("PAIR-PROBE jar-code-source");
        } catch (Exception e) {
            throw new IllegalStateException("PAIR-PROBE jar-code-source", e);
        }
    }
}
