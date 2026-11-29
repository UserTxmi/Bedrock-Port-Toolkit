package bedrockport.worldgenprobe;

import com.mojang.authlib.services.MinecraftServicesDiscoveryService;
import java.io.File;
import java.net.Proxy;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Optional;
import net.fabricmc.fabric.impl.registry.sync.trackers.vanilla.BlockInitTracker;
import net.fabricmc.loader.impl.game.minecraft.Hooks;
import net.minecraft.CrashReport;
import net.minecraft.SharedConstants;
import net.minecraft.commands.Commands;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.core.registries.Registries;
import net.minecraft.gizmos.GizmoCollector;
import net.minecraft.gizmos.Gizmos;
import net.minecraft.server.Bootstrap;
import net.minecraft.server.MinecraftServer;
import net.minecraft.server.Services;
import net.minecraft.server.WorldLoader;
import net.minecraft.server.WorldStem;
import net.minecraft.server.dedicated.DedicatedPlayerList;
import net.minecraft.server.dedicated.DedicatedServer;
import net.minecraft.server.dedicated.DedicatedServerSettings;
import net.minecraft.server.notifications.NotificationManager;
import net.minecraft.server.packs.repository.PackRepository;
import net.minecraft.server.packs.repository.ServerPacksSource;
import net.minecraft.server.permissions.LevelBasedPermissionSet;
import net.minecraft.util.Util;
import net.minecraft.util.datafix.DataFixers;
import net.minecraft.world.item.CreativeModeTabs;
import net.minecraft.world.level.LevelSettings;
import net.minecraft.world.level.WorldDataConfiguration;
import net.minecraft.world.level.levelgen.WorldGenSettings;
import net.minecraft.world.level.levelgen.presets.WorldPresets;
import net.minecraft.world.level.storage.LevelDataAndDimensions;
import net.minecraft.world.level.storage.LevelStorageSource;
import net.minecraft.world.level.storage.PrimaryLevelData;

/** The dedicated world-load path without the CLI, listener, or session discovery. */
public final class OfflineProbeServer extends DedicatedServer {
    private boolean crashed;
    private boolean stoppedCleanly;

    private OfflineProbeServer(Thread thread, LevelStorageSource.LevelStorageAccess storage,
                               PackRepository packs, WorldStem world, DedicatedServerSettings settings) {
        super(thread, storage, packs, world, Optional.empty(), settings, DataFixers.getDataFixer(),
                Services.create(MinecraftServicesDiscoveryService.createOffline(Proxy.NO_PROXY), new File(".")),
                null, new NotificationManager());
        notificationManager().setServer(this);
    }

    @Override
    protected boolean initServer() {
        setUsesAuthentication(false);
        setPlayerList(new DedicatedPlayerList(this, registries(), playerDataStorage));
        try (var ignored = Gizmos.withCollector(GizmoCollector.NOOP)) {
            loadLevel();
        }
        return true;
    }

    @Override
    protected void onServerCrash(CrashReport report) {
        crashed = true;
        super.onServerCrash(report);
    }

    @Override
    protected void stopServer() {
        super.stopServer();
        stoppedCleanly = true;
    }

    public static void start() throws Exception {
        var properties = Path.of("probe.properties");
        Files.writeString(properties, "level-seed=" + System.getProperty("bedrockport.probe.seed") + "\n");
        SharedConstants.tryDetectVersion();
        Bootstrap.bootStrap();
        Hooks.startServer(new File("."), null);
        // Match Fabric registry-sync's post-entrypoint hook in the dedicated CLI.
        BuiltInRegistries.bootStrap();
        BlockInitTracker.postFreeze();
        CreativeModeTabs.validate();
        Files.createDirectory(Path.of("world")); // Reject any reused world, even an empty directory.
        var storage = LevelStorageSource.createDefault(Path.of(".")).validateAndCreateAccess("world");
        var settings = new DedicatedServerSettings(properties);
        var packs = ServerPacksSource.createPackRepository(storage);
        var config = new WorldLoader.InitConfig(
                new WorldLoader.PackConfig(packs, WorldDataConfiguration.DEFAULT, false, true),
                Commands.CommandSelection.DEDICATED, LevelBasedPermissionSet.OWNER);
        WorldStem world = Util.blockUntilDone(executor -> WorldLoader.load(config, ctx -> {
            var dimensions = WorldPresets.createNormalWorldDimensions(ctx.datapackWorldRegistries());
            var baked = dimensions.bake(ctx.datapackDimensions().lookupOrThrow(Registries.LEVEL_STEM));
            var propertiesData = settings.getProperties();
            var level = new LevelSettings("Worldgen probe", propertiesData.gameMode.get(),
                    LevelSettings.DifficultySettings.DEFAULT, false, ctx.dataConfiguration());
            var data = new PrimaryLevelData(level, baked.specialWorldProperty(), baked.lifecycle());
            var gen = new WorldGenSettings(propertiesData.worldOptions, dimensions);
            return new WorldLoader.DataLoadOutput<>(new LevelDataAndDimensions.WorldDataAndGenSettings(data, gen),
                    baked.dimensionsRegistryAccess());
        }, WorldStem::new, Util.backgroundExecutor(), executor)).get();
        var server = MinecraftServer.spin(thread -> new OfflineProbeServer(thread, storage, packs, world, settings));
        server.getRunningThread().join();
        if (server.crashed || !server.stoppedCleanly || !Files.isRegularFile(Path.of("sample.json"))) {
            throw new IllegalStateException("probe did not complete with a clean server shutdown");
        }
    }
}
