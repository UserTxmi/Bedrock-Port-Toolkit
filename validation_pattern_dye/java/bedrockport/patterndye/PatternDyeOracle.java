package bedrockport.patterndye;

import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.List;
import net.fabricmc.api.ModInitializer;
import net.fabricmc.loader.api.FabricLoader;
import net.fabricmc.loader.api.metadata.ModOrigin;
import net.minecraft.core.Registry;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.core.registries.Registries;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.resources.Identifier;
import net.minecraft.resources.ResourceKey;
import net.minecraft.world.item.Item;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.crafting.CraftingInput;
import net.minecraft.world.item.crafting.Recipe;
import net.minecraft.world.item.crafting.RecipeType;
import net.minecraft.world.item.crafting.ShapedRecipe;

public final class PatternDyeOracle implements ModInitializer {
    private static final String MOD = "bedrock_port_generated";
    private static final String NS = "pattern_lab:";
    private static final String DYE = "minecraft:black_dye";
    private static final String INK = "minecraft:ink_sac";
    private static final String TILE = NS + "tile";

    @Override public void onInitialize() {
        Registry.register(BuiltInRegistries.TEST_FUNCTION, Identifier.parse("bedrock_port_gametest:pattern_dye/independent_recipe_manager"),
            PatternDyeOracle::verify);
    }

    private static String jarOrigin(GameTestHelper test) {
        try {
            var jar = Path.of(System.getProperty("bpt.pattern.jar")).toRealPath();
            var origin = FabricLoader.getInstance().getModContainer(MOD).orElseThrow().getOrigin();
            test.assertTrue(origin.getKind()==ModOrigin.Kind.PATH && origin.getPaths().size()==1
                && origin.getPaths().getFirst().toRealPath().equals(jar), "PATTERN-GATE jar-fabric-origin");
            var entry = Class.forName("bedrockport.generated.GeneratedMod",false,PatternDyeOracle.class.getClassLoader());
            var domain = entry.getProtectionDomain().getCodeSource();
            test.assertTrue(domain!=null && Path.of(domain.getLocation().toURI()).toRealPath().equals(jar),
                "PATTERN-GATE jar-code-source");
            var hash = HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(Files.readAllBytes(jar)));
            test.assertTrue(hash.equals(System.getProperty("bpt.pattern.sha")), "PATTERN-GATE jar-digest");
            return hash;
        } catch (Exception ex) {
            throw new IllegalStateException("PATTERN-GATE jar-assertion", ex);
        }
    }

    private static Item named(GameTestHelper test, String id) {
        var ident = Identifier.parse(id);
        var item = BuiltInRegistries.ITEM.getOptional(ident).orElseThrow();
        test.assertTrue(ident.equals(BuiltInRegistries.ITEM.getKey(item)), "PATTERN-GATE registry-identities");
        return item;
    }

    private static CraftingInput grid(Item chip, Item dye, Item ink, String... rows) {
        int width=rows[0].length();
        var items=new ArrayList<ItemStack>();
        for(String row:rows) {
            if(row.length()!=width) throw new AssertionError("PATTERN-GATE grid-sentinel");
            for(int i=0; i<width; ++i) items.add(switch(row.charAt(i)) {
                case 'C' -> new ItemStack(chip,1);
                case 'D' -> new ItemStack(dye,1);
                case 'I' -> new ItemStack(ink,1);
                case ' ' -> ItemStack.EMPTY;
                default -> throw new AssertionError("PATTERN-GATE grid-sentinel");
            });
        }
        return CraftingInput.of(width,rows.length,items);
    }

    private static ResourceKey<Recipe<?>> key(String recipe) {
        return ResourceKey.create(Registries.RECIPE, Identifier.parse(NS+recipe));
    }

    private static void accepted(GameTestHelper t, String stage, String recipe, CraftingInput input, Item tile, int count) {
        var id=key(recipe);
        var level=t.getLevel();
        var manager=level.getServer().getRecipeManager();
        t.assertTrue(manager.byKey(id).orElseThrow().value() instanceof ShapedRecipe, "PATTERN-GATE shaped-recipe-kind");
        var match=manager.getRecipeFor(RecipeType.CRAFTING,input,level,id)
            .orElseThrow(() -> t.assertionException("PATTERN-GATE "+stage));
        t.assertValueEqual(match.id(),id,"PATTERN-GATE "+stage);
        var made=match.value().assemble(input);
        t.assertTrue(made.is(tile)&&made.getCount()==count,"PATTERN-GATE "+stage+"-result");
    }

    private static void rejected(GameTestHelper t, String stage, String recipe, CraftingInput input) {
        var id=key(recipe);
        var level=t.getLevel();
        var manager=level.getServer().getRecipeManager();
        var exact=manager.byKey(id).orElseThrow().value();
        t.assertTrue(exact instanceof ShapedRecipe, "PATTERN-GATE shaped-recipe-kind");
        t.assertFalse(((ShapedRecipe)exact).matches(input,level), "PATTERN-GATE "+stage);
        // A recipe hint is not a filter; also reject any match from the only
        // four ordinary custom recipes that the artifact preflight admits.
        var seen=manager.getRecipeFor(RecipeType.CRAFTING,input,level,id);
        t.assertTrue(seen.isEmpty() || !List.of(key("checker"),key("column"),key("tile_recipe"),key("blend"))
            .contains(seen.get().id()), "PATTERN-GATE "+stage);
    }

    private static void verify(GameTestHelper t) {
        var digest=jarOrigin(t);
        Item chip=named(t,NS+"chip"), tile=named(t,TILE), dye=named(t,DYE), ink=named(t,INK);
        t.assertTrue(dye!=ink && chip!=tile,"PATTERN-GATE registry-identities");
        // Both admitted inputs are self-reflecting across X. Do not encode an
        // unverified rule about which alternate layouts Bedrock mirrors.
        accepted(t,"checker-canonical","checker",grid(chip,dye,ink,"CC","DD"),tile,2);
        accepted(t,"column-canonical","column",grid(chip,dye,ink,"DCD"," C "," C "),tile,3);
        rejected(t,"checker-ink","checker",grid(chip,dye,ink,"CC","DI"));
        rejected(t,"column-ink","column",grid(chip,dye,ink,"ICD"," C "," C "));
        rejected(t,"checker-former-diagonal","checker",grid(chip,dye,ink,"CD","DC"));
        rejected(t,"checker-former-diagonal-mirror","checker",grid(chip,dye,ink,"DC","CD"));
        rejected(t,"checker-vertical-flip","checker",grid(chip,dye,ink,"DD","CC"));
        rejected(t,"column-left","column",grid(chip,dye,ink,"DCD","C  "," C "));
        rejected(t,"column-right","column",grid(chip,dye,ink,"DCD","  C"," C "));
        rejected(t,"column-missing-slot","column",grid(chip,dye,ink,"DCD"," C ","   "));
        try {
            Files.writeString(Path.of(System.getProperty("bpt.pattern.receipt")),
                "schema=1\njar="+digest+"\nchecker=pattern_lab:tile*2\ncolumn=pattern_lab:tile*3\n"+
                "ink_sac=2-rejected\nwrong_layout=5-rejected\nmissing_slot=1-rejected\n",
                StandardOpenOption.CREATE_NEW);
        } catch (java.io.IOException ex) { throw new java.io.UncheckedIOException(ex); }
        t.succeed();
    }
}
