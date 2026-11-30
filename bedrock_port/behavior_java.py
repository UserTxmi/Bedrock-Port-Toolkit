"""Minecraft 26.3 source for the validated native mob subset."""
from .entity_java import SOURCES


_MOD_SOURCE = """\
package @PACKAGE@;

import net.fabricmc.api.ModInitializer;
import net.fabricmc.fabric.api.object.builder.v1.entity.FabricDefaultAttributeRegistry;
import net.minecraft.core.Registry;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.core.registries.Registries;
import net.minecraft.resources.Identifier;
import net.minecraft.resources.ResourceKey;
import net.minecraft.world.entity.EntityType;
import net.minecraft.world.entity.Mob;
import net.minecraft.world.entity.MobCategory;
import net.minecraft.world.entity.PathfinderMob;
import net.minecraft.world.entity.ai.attributes.Attributes;
import net.minecraft.world.entity.ai.goal.MeleeAttackGoal;
import net.minecraft.world.entity.ai.goal.RandomStrollGoal;
import net.minecraft.world.entity.ai.goal.TemptGoal;
import net.minecraft.world.item.Items;
import net.minecraft.world.level.Level;
import net.minecraft.world.level.material.PushReaction;

public final class PreviewMod implements ModInitializer {
    static final String MOD = "@MOD@";
    static EntityType<PreviewEntity> type;

    @Override
    public void onInitialize() {
        var id = Identifier.fromNamespaceAndPath("@NAMESPACE@", "@NAME@");
        var key = ResourceKey.create(Registries.ENTITY_TYPE, id);
        if (BuiltInRegistries.ENTITY_TYPE.containsKey(id)) {
            throw new IllegalStateException("Entity ID already registered: " + id);
        }
        type = Registry.register(BuiltInRegistries.ENTITY_TYPE, id,
            EntityType.Builder.of(PreviewEntity::new, MobCategory.MISC)
                .sized(@WIDTH@F, @HEIGHT@F).noLootTable().build(key));
        FabricDefaultAttributeRegistry.register(type, Mob.createMobAttributes()
@ATTRIBUTES@);
    }

    static final class PreviewEntity extends PathfinderMob {
        PreviewEntity(EntityType<? extends PathfinderMob> type, Level level) {
            super(type, level);
            setHealth(@CURRENT@F);
        }

        @Override
        protected void registerGoals() {
@GOALS@
        }
@PUSHABLE@
    }
}
"""

_TARGET_SOURCE = """\
package @PACKAGE@;

import java.util.EnumSet;
import net.minecraft.world.entity.EntityType;
import net.minecraft.world.entity.LivingEntity;
import net.minecraft.world.entity.PathfinderMob;
import net.minecraft.world.entity.ai.goal.Goal;
import net.minecraft.world.entity.ai.navigation.GroundPathNavigation;
import net.minecraft.world.entity.player.Player;
import net.minecraft.world.phys.AABB;

/** One exact type rule. The two source distances constrain acquisition and retention. */
final class ExactTargetGoal extends Goal {
    private final PathfinderMob mob;
    private final EntityType<?> type;
    private final double maxDist;
    private final double withinRadius;
    private final GroundPathNavigation reachProbe;
    private LivingEntity selected;

    ExactTargetGoal(PathfinderMob mob, EntityType<?> type, double maxDist, double withinRadius,
                    boolean mustReach) {
        this.mob = mob;
        this.type = type;
        this.maxDist = maxDist;
        this.withinRadius = withinRadius;
        // Probe current reachability without reusing or changing the active action path.
        this.reachProbe = mustReach ? new GroundPathNavigation(mob, mob.level()) : null;
        setFlags(EnumSet.of(Flag.TARGET));
    }

    private boolean eligible(LivingEntity candidate, double distanceSquared) {
        if (candidate.getType() != type || !candidate.isAlive() || candidate.level() != mob.level()
                || distanceSquared > maxDist * maxDist || distanceSquared > withinRadius * withinRadius
                || !mob.canAttack(candidate)
                || candidate instanceof Player player && (player.isCreative() || player.isSpectator())
                || !mob.getSensing().hasLineOfSight(candidate)) {
            return false;
        }
        if (reachProbe == null) return true;
        var path = reachProbe.createPath(candidate, 0);
        return path != null && path.canReach();
    }

    @Override
    public boolean canUse() {
        selected = null;
        var box = AABB.ofSize(mob.position(), 2 * withinRadius, 2 * withinRadius, 2 * withinRadius);
        double nearest = Double.POSITIVE_INFINITY;
        for (var candidate : mob.level().getEntitiesOfClass(LivingEntity.class, box,
                entity -> entity != mob && entity.getType() == type)) {
            double distanceSquared = mob.distanceToSqr(candidate);
            if (distanceSquared < nearest && eligible(candidate, distanceSquared)) {
                nearest = distanceSquared;
                selected = candidate;
            }
        }
        return selected != null;
    }

    @Override
    public boolean canContinueToUse() {
        return selected != null && mob.getTarget() == selected && eligible(selected, mob.distanceToSqr(selected));
    }

    @Override
    public void start() {
        mob.setTarget(selected);
    }

    @Override
    public void stop() {
        if (mob.getTarget() == selected) mob.setTarget(null);
        selected = null;
    }
}
"""


def _number(value):
    """Emit a Java double with exact binary64 value, including subnormals."""
    return float(value).hex()


def sources(profile, mod, package, *, locomotion):
    """Render Java after behavior/visual validation; reuse the native renderer and model."""
    physics = profile["physics"]["values"]
    health = physics["health"]
    attributes = {"MAX_HEALTH": health["max"], "MOVEMENT_SPEED": physics["movement_speed"]["value"]}
    if "attack_damage" in physics:
        attributes["ATTACK_DAMAGE"] = physics["attack_damage"]
    if "knockback_resistance" in physics:
        attributes["KNOCKBACK_RESISTANCE"] = physics["knockback_resistance"]["value"]
    goals = []
    has_target = False
    for goal in profile["goals"]["values"]["goals"]:
        kind = goal["kind"]
        if kind == "nearest_attackable_target":
            has_target = True
            entity_type = {"minecraft:cow": "COW", "minecraft:player": "PLAYER"}[goal["entity_type"]]
            implementation = (f"ExactTargetGoal(this, net.minecraft.world.entity.EntityTypes.{entity_type}, "
                              f"{_number(goal['max_dist'])}, {_number(goal['within_radius'])}, "
                              f"{str(goal['must_reach']).lower()})")
        else:
            speed = _number(goal["speed_multiplier"])
            if kind == "melee_attack":
                implementation = f"MeleeAttackGoal(this, {speed}, true)"
            elif kind == "tempt":
                attributes["TEMPT_RANGE"] = None  # Register the native attribute default.
                implementation = f"TemptGoal(this, {speed}, item -> item.is(Items.WHEAT), false)"
            else:
                implementation = f"RandomStrollGoal(this, {speed})"
        goals.append(f"            {goal['selector']}Selector.addGoal({goal['priority']}, new {implementation});")
    pushable = physics.get("pushable", {})
    push_methods = ""
    if "is_pushable" in pushable:
        push_methods += ("\n        @Override\n        public boolean isPushable() {\n"
                         f"            return {str(pushable['is_pushable']).lower()} && super.isPushable();\n"
                         "        }\n")
    if "is_pushable_by_piston" in pushable:
        reaction = "PUSH_PULL" if pushable["is_pushable_by_piston"] else "IGNORE_ENTITY"
        push_methods += ("\n        @Override\n        public PushReaction getPistonPushReaction() {\n"
                         f"            return PushReaction.{reaction};\n"
                         "        }\n")
    namespace, name = profile["id"].split(":")
    collision = physics["collision_box"]
    substitutions = {"MOD": mod, "PACKAGE": package, "NAMESPACE": namespace, "NAME": name,
                     "WIDTH": _number(collision["width"]), "HEIGHT": _number(collision["height"]),
                     "CURRENT": _number(health.get("current", health["max"])), "PUSHABLE": push_methods,
                     "ATTRIBUTES": "\n".join(f"            .add(Attributes.{key}"
                                              + (f", {_number(value)})" if value is not None else ")")
                                              for key, value in attributes.items()),
                     "GOALS": "\n".join(goals)}
    main = _MOD_SOURCE
    for key, value in substitutions.items():
        main = main.replace(f"@{key}@", value)
    result = {name: java.replace("package bedrockport.entitypreview;", f"package {package};", 1)
              for name, java in SOURCES.items() if name != "PreviewMod.java"}
    if locomotion:
        result["PreviewModel.java"] = result["PreviewModel.java"].replace(
            "if (clip == null) return;\n        // Both begin at spawn in a single-clip preview, but only clip time wraps/clamps.",
            "if (clip == null || state.walkAnimationSpeed <= 0.01F) return;\n"
            "        // Locomotion phase follows native walk progress; lifetime waves still use age.",
        ).replace("double time = life;", "double time = Math.max(0, state.walkAnimationPos / 20.0);")
    result["PreviewMod.java"] = main
    if has_target:
        result["ExactTargetGoal.java"] = _TARGET_SOURCE.replace("@PACKAGE@", package)
    return result
