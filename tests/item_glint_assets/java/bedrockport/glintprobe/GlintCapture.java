package bedrockport.glintprobe;

import java.awt.image.BufferedImage;
import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import javax.imageio.ImageIO;
import net.fabricmc.fabric.api.client.gametest.v1.FabricClientGameTest;
import net.fabricmc.fabric.api.client.gametest.v1.context.ClientGameTestContext;
import net.minecraft.client.gui.screens.worldselection.WorldCreationUiState.SelectedGameMode;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.resources.Identifier;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.level.levelgen.presets.WorldPresets;

public final class GlintCapture implements FabricClientGameTest {
    private record State(String label, String stack) {}
    private static final State[] STATES = {
        new State("chip", "{id:'pixelkiln:chip',count:1}"),
        new State("positive", "{id:'pixelkiln:chip',count:1,components:{'minecraft:enchantment_glint_override':true}}"),
        new State("removed", "{id:'pixelkiln:bright',count:1,components:{'!minecraft:enchantment_glint_override':{}}}"),
        new State("bright", "{id:'pixelkiln:bright',count:1}")
    };
    private static final int[] DELAYS = {3, 7, 11, 5, 13};
    private static final int SIDE = 64;

    // Keep Fabric's full screenshots as primary evidence. Python checks uniformly
    // sampled RGB pixels, not a colour count or a success bit supplied by the client.
    private static void capture(ClientGameTestContext context, Path frames, String label) throws IOException {
        BufferedImage img = ImageIO.read(context.takeScreenshot("glint-" + label).toFile());
        if (img == null) throw new IOException("screenshot is not an image");
        int span = Math.min(img.getWidth(), img.getHeight()) / 3;
        if (span < SIDE) throw new IOException("framebuffer too small");
        int x0 = (img.getWidth() - span) / 2, y0 = (img.getHeight() - span) / 2;
        try (var out = Files.newOutputStream(frames.resolve(label + ".ppm"), StandardOpenOption.CREATE_NEW,
                StandardOpenOption.WRITE)) {
            out.write(("P6\n" + SIDE + " " + SIDE + "\n255\n").getBytes(StandardCharsets.US_ASCII));
            byte[] row = new byte[SIDE * 3];
            for (int y = 0; y < SIDE; y++) {
                for (int x = 0; x < SIDE; x++) {
                    int rgb = img.getRGB(x0 + (2 * x + 1) * span / (2 * SIDE),
                                         y0 + (2 * y + 1) * span / (2 * SIDE));
                    row[3*x] = (byte) (rgb >> 16);
                    row[3*x+1] = (byte) (rgb >> 8);
                    row[3*x+2] = (byte) rgb;
                }
                out.write(row);
            }
        }
    }

    @Override
    public void runTest(ClientGameTestContext context) {
        Path frames = Path.of(System.getProperty("bedrockport.glint.frames"));
        try (var world = context.worldBuilder().adjustSettings(settings -> {
            settings.setSeed("62231");
            settings.setGameMode(SelectedGameMode.CREATIVE);
            settings.setWorldType(settings.getNormalPresetList().stream()
                .filter(entry -> entry.preset().is(WorldPresets.FLAT)).findFirst().orElseThrow());
        }).create()) {
            Files.createDirectory(frames); // Refuse to mix frames from different runs.
            context.runOnClient(client -> {
                for (String id : new String[]{"pixelkiln:chip", "pixelkiln:bright"}) {
                    var item = BuiltInRegistries.ITEM.getValue(Identifier.parse(id));
                    if (item == null || !id.equals(BuiltInRegistries.ITEM.getKey(item).toString())
                            || new ItemStack(item).isEnchanted()) {
                        throw new AssertionError("expected registered, unenchanted " + id);
                    }
                }
            });
            var server = world.getServer();
            server.runCommand("time set noon");
            server.runCommand("weather clear");
            server.runCommand("fill -4 -60 -2 4 -55 -2 minecraft:black_concrete");
            server.runCommand("tp @p 0.5 -60 4.5 180 0");
            server.runCommand("summon minecraft:item_display 0.5 -58.38 0.5 "
                + "{Tags:['bpt_glint'],item_display:'fixed',billboard:'fixed',brightness:{block:15,sky:15}}");
            world.getConnection().waitForChunksRender();
            world.getConnection().waitForClientboundPackets();
            context.waitTicks(10);
            capture(context, frames, "empty");
            for (State state : STATES) {
                // Replace the whole stack, so no component can leak from the preceding control.
                server.runCommand("data modify entity @e[type=minecraft:item_display,tag=bpt_glint,limit=1] "
                    + "item set value " + state.stack());
                world.getConnection().waitForClientboundPackets();
                context.waitTicks(5);
                for (int i = 0; i < DELAYS.length; i++) {
                    context.waitTicks(DELAYS[i]);
                    capture(context, frames, state.label() + "-" + i);
                }
            }
        } catch (IOException ex) {
            throw new UncheckedIOException(ex);
        }
    }
}
