import { system } from "@minecraft/server";

system.beforeEvents.startup.subscribe(startup => {
    startup.itemComponentRegistry.registerCustomComponent("mechanic_probe:after_cracker", {
        onConsume(event) {
            const eater = event.source;
            if (eater?.isValid) {
                eater.addEffect("minecraft:night_vision", 137, { amplifier: 1 });
            }
        }
    });
});
