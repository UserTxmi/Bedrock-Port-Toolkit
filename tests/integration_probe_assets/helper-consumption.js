import { system } from '@minecraft/server';
const component = 'callback_probe:after_biscuit';

function bind(registry, id) {
    registry.registerCustomComponent(id, {
        onConsume(event) {
            const eater = event.source;
            if (eater?.isValid) {
                eater.addEffect('minecraft:speed', 149, { amplifier: 2 });
            }
        }
    });
}

function install(startup, key) {
    const registry = startup.itemComponentRegistry;
    bind(registry, key);
}

system.beforeEvents.startup.subscribe(event => {
    install(event, component);
});
