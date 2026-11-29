package bedrockport.worldgenprobe;

import net.fabricmc.api.EnvType;
import net.fabricmc.loader.impl.launch.knot.Knot;

public final class BootstrapProbe {
    public static void main(String[] args) throws ReflectiveOperationException {
        ClassLoader loader = new Knot(EnvType.SERVER).init(args);
        loader.loadClass("bedrockport.worldgenprobe.OfflineProbeServer")
                .getMethod("start").invoke(null);
    }
}
