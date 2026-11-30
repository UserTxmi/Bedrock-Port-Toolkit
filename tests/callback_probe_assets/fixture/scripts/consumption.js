import { system as server } from '@minecraft/server';
const component = 'callback_probe:after_biscuit';
const biscuit = component;
function register({ itemComponentRegistry: registry }) {
    const target = registry;
    target.registerCustomComponent(biscuit, {
        onConsume(event) {
            const eater = event.source;
            if (eater?.isValid) {
                eater.addEffect('minecraft:speed', 149, { amplifier: 2 });
            }
        }
    });
}
server.beforeEvents.startup.subscribe(register);
