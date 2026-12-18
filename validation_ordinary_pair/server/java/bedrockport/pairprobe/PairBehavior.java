package bedrockport.pairprobe;

import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.util.HashSet;
import java.util.Set;
import net.fabricmc.api.ModInitializer;
import net.minecraft.core.BlockPos;
import net.minecraft.core.Registry;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.resources.Identifier;
import net.minecraft.world.entity.Entity;
import net.minecraft.world.entity.EntityTypes;
import net.minecraft.world.entity.PathfinderMob;
import net.minecraft.world.entity.ai.attributes.Attributes;
import net.minecraft.world.level.block.Blocks;
import net.minecraft.world.level.block.Rotation;
import net.minecraft.world.level.material.PushReaction;
import net.minecraft.world.phys.Vec3;

public final class PairBehavior implements ModInitializer {
    private static final String HINGE = "behavior_probe:hinge";
    private static final String FINCH = "trail_lab:finch";
    static final String HINGE_PREFIX = "bedrockport.generated.mobpair.e35f7c241741a3e6caeca2caff8b4cfd4f27036e71fc8a879ec802ed45301ab47";
    static final String FINCH_PREFIX = "bedrockport.generated.mobpair.e8cf400239e848a0959c7c759294a2f1a90fc66a8bb992f626285aaf947194f42";

    @Override public void onInitialize() {
        Registry.register(BuiltInRegistries.TEST_FUNCTION, Identifier.parse("bedrock_port_gametest:static_pair/shared_jar_behavior"),
            PairBehavior::live);
    }

    private static PathfinderMob mob(GameTestHelper test, String id, int x, int z, String pkg, ProductOrigin origin) {
        var ident = Identifier.parse(id);
        var type = BuiltInRegistries.ENTITY_TYPE.getOptional(ident).orElseThrow();
        var entity = test.spawn(type, x, 1, z);
        if (!(entity instanceof PathfinderMob value))
            throw test.assertionException("PAIR-PROBE registry-or-pathfinder");
        test.assertTrue(value.isAlive() && value.getType() == type && ident.equals(BuiltInRegistries.ENTITY_TYPE.getKey(type)),
            "PAIR-PROBE wrong-id-or-dead");
        test.assertTrue(value.getClass().getName().equals(pkg + ".PreviewMod$PreviewEntity"), "PAIR-PROBE profile-class");
        origin.clazz(value.getClass());
        return value;
    }

    private static void near(GameTestHelper t, double actual, double expected, String code) {
        t.assertTrue(Double.isFinite(actual) && Math.abs(actual-expected) <= 0.00001d, code);
    }

    private static void physical(GameTestHelper t, PathfinderMob m, boolean finch) {
        near(t, m.getHealth(), finch ? 16 : 13, "PAIR-PROBE initial-health");
        near(t, m.getMaxHealth(), finch ? 20 : 23, "PAIR-PROBE max-health");
        near(t, m.getAttributeValue(Attributes.MOVEMENT_SPEED), finch ? .24 : .27, "PAIR-PROBE movement-speed");
        near(t, m.getAttributeValue(Attributes.ATTACK_DAMAGE), 3, "PAIR-PROBE attack-damage");
        near(t, m.getAttributeValue(Attributes.KNOCKBACK_RESISTANCE), finch ? .2 : .375, "PAIR-PROBE knockback");
        near(t, m.getBoundingBox().getXsize(), finch ? .7 : .75, "PAIR-PROBE width-x");
        near(t, m.getBoundingBox().getZsize(), finch ? .7 : .75, "PAIR-PROBE width-z");
        near(t, m.getBoundingBox().getYsize(), finch ? 1.1 : 1.25, "PAIR-PROBE height");
        t.assertFalse(m.isNoGravity(), "PAIR-PROBE gravity");
        t.assertTrue(m.isPushable() != finch, "PAIR-PROBE distinct-pushability");
        if (finch) t.assertTrue(m.getPistonPushReaction() == PushReaction.IGNORE_ENTITY, "PAIR-PROBE finch-piston");
    }

    private static void witness(Set<String> seen, String safeCode) {
        if (seen.add(safeCode)) System.out.println("PAIR-WITNESS " + safeCode);
    }

    private static void arena(GameTestHelper t) {
        var box = t.getBounds();
        t.assertTrue(t.getTestRotation()==Rotation.NONE, "PAIR-PROBE arena-rotation");
        t.assertTrue(box.getXsize()==14 && box.getYsize()==6 && box.getZsize()==23, "PAIR-PROBE arena-dimensions");
        for (int x=0; x<14; x++) for (int z=0; z<23; z++) {
            var floor=t.absolutePos(new BlockPos(x,0,z));
            var route=t.absolutePos(new BlockPos(x,1,z));
            t.assertTrue(box.contains(Vec3.atCenterOf(route)), "PAIR-PROBE arena-route-outside");
            t.assertTrue(t.getLevel().getBlockState(floor).is(Blocks.STONE), "PAIR-PROBE arena-floor");
            t.assertTrue(t.getLevel().getBlockState(route).isAir() &&
                t.getLevel().getBlockState(route.above()).isAir(), "PAIR-PROBE arena-obstruction");
            t.assertTrue(t.getLevel().isPositionEntityTicking(route), "PAIR-PROBE arena-route-not-ticking");
        }
    }

    private static void actorsInsideTickingArena(GameTestHelper t, Entity... actors) {
        var box=t.getBounds();
        for (var actor:actors) {
            t.assertTrue(box.contains(actor.position()), "PAIR-PROBE arena-actor-outside");
            t.assertTrue(t.getLevel().isPositionEntityTicking(actor.blockPosition()), "PAIR-PROBE arena-actor-not-ticking");
        }
    }

    static void live(GameTestHelper t) {
        var seen = new HashSet<String>();
        var proof = ProductOrigin.verify();
        witness(seen, "jar-origin");
        arena(t);
        witness(seen, "authored-arena-and-route-ticking");
        var hinge = mob(t,HINGE,2,4,HINGE_PREFIX,proof);
        var finch = mob(t,FINCH,2,18,FINCH_PREFIX,proof);
        t.assertTrue(hinge.getType() != finch.getType() && hinge.getClass() != finch.getClass(), "PAIR-PROBE aliased-mobs");
        physical(t,hinge,false); physical(t,finch,true);
        witness(seen, "registered-physical-both");

        // One accessible authored cow target in each lane, plus a protected-type distractor.
        var hc=t.spawnWithNoFreeWill(EntityTypes.COW,9,1,4);
        var fc=t.spawnWithNoFreeWill(EntityTypes.COW,9,1,18);
        var hp=t.spawnWithNoFreeWill(EntityTypes.PIG,4,1,6);
        var fp=t.spawnWithNoFreeWill(EntityTypes.PIG,4,1,20);
        Vec3 hStart=hinge.position();
        Vec3[] fStart={null};
        boolean[] walking={false,false}, selected={false,false}, moved={false};
        int[] beyond={0};
        float[] health={hc.getHealth(),fc.getHealth(),hp.getHealth(),fp.getHealth()};
        t.assertTrue(hinge.distanceTo(hc)>6.5 && hinge.distanceTo(hc)<9 &&
            finch.distanceTo(fc)>6.5 && finch.distanceTo(fc)<8, "PAIR-PROBE setup-distance");
        witness(seen, "initial-target-geometry");
        actorsInsideTickingArena(t, hinge, finch, hc, fc, hp, fp);
        t.assertTrue(hinge.hasLineOfSight(hc), "PAIR-PROBE hinge-initial-obstructed");
        t.assertTrue(finch.hasLineOfSight(fc), "PAIR-PROBE finch-far-obstructed");
        witness(seen, "both-initial-los-clear");
        witness(seen, switch (t.getTestRotation()) {
            case NONE -> "rotation-none";
            case CLOCKWISE_90 -> "rotation-clockwise-90";
            case CLOCKWISE_180 -> "rotation-clockwise-180";
            case COUNTERCLOCKWISE_90 -> "rotation-counterclockwise-90";
        });

        t.onEachTick(() -> {
            actorsInsideTickingArena(t, hinge, finch, hc, fc, hp, fp);
            t.assertTrue(hinge.getTarget() == null || hinge.getTarget() == hc, "PAIR-PROBE hinge-wrong-target");
            t.assertTrue(finch.getTarget() == null || finch.getTarget() == fc, "PAIR-PROBE finch-wrong-target");
            if (!moved[0] && finch.distanceTo(fc) > 6.25 && finch.distanceTo(fc) < 8) {
                ++beyond[0];
                t.assertTrue(finch.getTarget() == null, "PAIR-PROBE finch-outside-range");
            }
            selected[0] |= hinge.getTarget() == hc;
            if (moved[0]) selected[1] |= finch.getTarget() == fc;
            walking[0] |= advancing(hinge,hStart,hc);
            if (moved[0]) walking[1] |= advancing(finch,fStart[0],fc);
            near(t,hp.getHealth(),health[2],"PAIR-PROBE hinge-pig-damaged");
            near(t,fp.getHealth(),health[3],"PAIR-PROBE finch-pig-damaged");
            // Observe completion milestones, without changing targets, paths, controls,
            // scheduling, thresholds, assertions, or the canonical success receipt.
            if (beyond[0] >= 3) witness(seen,"finch-far-minimum");
            if (selected[0]) witness(seen,"hinge-selected-own-cow");
            if (selected[1]) witness(seen,"finch-selected-own-cow");
            if (walking[0]) witness(seen,"hinge-reachable-travel");
            if (walking[1]) witness(seen,"finch-reachable-travel");
            if (hc.getHealth()<health[0]) witness(seen,"hinge-cow-wounded");
            if (fc.getHealth()<health[1]) witness(seen,"finch-cow-wounded");
            if (hc.getHealth()<health[0] && hc.getLastDamageSource()!=null &&
                    hc.getLastDamageSource().getEntity()==hinge) witness(seen,"hinge-attributed-damage");
            if (fc.getHealth()<health[1] && fc.getLastDamageSource()!=null &&
                    fc.getLastDamageSource().getEntity()==finch) witness(seen,"finch-attributed-damage");
        });

        t.runAfterDelay(8,() -> {
            t.assertTrue(beyond[0] >= 3, "PAIR-PROBE missing-finch-range-control");
            fStart[0]=finch.position();
            // Reposition only the control cow; never move the entity under test or set targets/paths.
            fc.snapTo(fc.getX()-3.0,fc.getY(),fc.getZ(),0,0);
            t.assertTrue(finch.distanceTo(fc)>2.5 && finch.distanceTo(fc)<5.6, "PAIR-PROBE missing-finch-positive-control");
            actorsInsideTickingArena(t, finch, fc);
            t.assertTrue(finch.hasLineOfSight(fc), "PAIR-PROBE finch-near-obstructed");
            moved[0]=true;
            witness(seen,"finch-near-control-set");
        });

        t.succeedWhen(() -> {
            t.assertTrue(moved[0] && selected[0] && selected[1] && walking[0] && walking[1],
                "PAIR-PROBE missing-live-pursuit");
            t.assertTrue(hc.getHealth() < health[0] && fc.getHealth() < health[1], "PAIR-PROBE no-pursuit-damage");
            t.assertTrue(hc.getLastDamageSource() != null && hc.getLastDamageSource().getEntity() == hinge &&
                fc.getLastDamageSource() != null && fc.getLastDamageSource().getEntity() == finch,
                "PAIR-PROBE wrong-damage-owner");
            try {
                Files.writeString(Path.of(System.getProperty("bpt.pair.server")), "schema=1\njar="+proof.hash+
                    "\nhinge=original-authored-pursuit\nfinch=bounded-authored-pursuit\nfinch-far-ticks="+beyond[0]+
                    "\ncontrols=two-unwounded-pigs\n", StandardOpenOption.CREATE_NEW);
            } catch (java.io.IOException e) { throw new java.io.UncheckedIOException(e); }
        });
    }

    private static boolean advancing(PathfinderMob m, Vec3 start, net.minecraft.world.entity.Mob target) {
        var path=m.getNavigation().getPath();
        return m.getTarget()==target && path!=null && path.canReach() && !path.isDone() && m.onGround()
            && m.position().distanceTo(start)>.55 && m.distanceTo(target)<start.distanceTo(target.position())-.5;
    }
}
