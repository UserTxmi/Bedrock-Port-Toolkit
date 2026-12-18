package bedrockport.pairprobe;

import com.google.gson.Gson;
import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.util.ArrayList;
import java.util.List;
import net.fabricmc.fabric.api.client.gametest.v1.FabricClientGameTest;
import net.fabricmc.fabric.api.client.gametest.v1.context.ClientGameTestContext;
import net.minecraft.client.Minecraft;
import net.minecraft.client.gui.screens.worldselection.WorldCreationUiState.SelectedGameMode;
import net.minecraft.client.model.geom.ModelPart;
import net.minecraft.client.renderer.entity.state.LivingEntityRenderState;
import net.minecraft.client.renderer.feature.ModelFeatureRenderer;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.resources.Identifier;
import net.minecraft.world.level.levelgen.presets.WorldPresets;
import net.minecraft.world.entity.EntityType;

public final class PairDraws implements FabricClientGameTest {
    private static final int[][] WINDOWS={{4,8},{12,17},{22,29}};
    private static final Shape[] W={
        new Shape("behavior_probe:hinge","35f7c241741a3e6caeca2caff8b4cfd4f27036e71fc8a879ec802ed45301ab47",
            "96bde6f233a3fc1ea524825b3c22ecf11b4a63818a81070c2c3f96b8062331b2", -.5,
            new double[]{-1,-8,0},new double[]{-5,-3,2},36.86989765),
        new Shape("trail_lab:finch","8cf400239e848a0959c7c759294a2f1a90fc66a8bb992f626285aaf947194f42",
            "403cf05907fcc8666e003d3180c8ff8ba8a964268fc6f0a3cef709a70358f7d9",1.5,
            new double[]{0,-8,0},new double[]{-3,-1,0},10)
    };
    private record Shape(String id,String key,String sha,double x,double[] root,double[] leaf,double leafDegrees) {
        Identifier tex(){return Identifier.parse("bedrock_port_mob_"+key+":textures/entity/preview.png");}
        String clazz(){return "bedrockport.generated.mobpair.e"+key+".PreviewModel";}
    }
    private record Sample(float age,String id,String texture,String texture_sha,String model,double x,double y,double z,
                          float[] first,float[] second,float walk,float walk_pos){}
    private record Receipt(String jar_sha256,String measurement,List<Sample> hinge,List<Sample> finch){}
    private static final List<List<Sample>> OBS=List.of(new ArrayList<>(), new ArrayList<>());
    private static ProductOrigin proof;
    private static EntityType<?> hinge,finch;

    static void require(boolean value,String label){if(!value)throw new AssertionError("PAIR-PROBE "+label);}
    private static void near(double value,double expected,String label){
        require(Double.isFinite(value)&&Math.abs(value-expected)<=.0001,label);
    }
    private static void cube(ModelPart bone,int size){
        require(bone.visible&&!bone.skipDraw&&bone.getAllParts().size()==size&&bone.hasChild("cube0"),"draw-bone");
        ModelPart cube=bone.getChild("cube0");
        require(cube.visible&&!cube.skipDraw&&!cube.isEmpty()&&cube.getAllParts().size()==1,"draw-cube-leaf");
    }
    private static float[] pose(ModelPart b,double[] p,double rz){
        near(b.x,p[0],"draw-poses"); near(b.y,p[1],"draw-poses"); near(b.z,p[2],"draw-poses");
        near(b.xRot,0,"draw-rotation"); near(b.yRot,0,"draw-rotation"); near(b.zRot,Math.toRadians(rz),"draw-rotation");
        return new float[]{b.x,b.y,b.z,b.xRot,b.yRot,b.zRot};
    }

    public static void observe(ModelFeatureRenderer.Submit<?> sub,LivingEntityRenderState state){
        var slot=state.entityType==hinge?0:state.entityType==finch?1:-1;
        if(proof==null||slot<0) return;
        var records=OBS.get(slot); if(records.size()>=WINDOWS.length)return;
        var window=WINDOWS[records.size()]; float age=state.ageInTicks;
        if(!(age>=window[0]&&age<window[1]))return;
        var s=W[slot]; var id=BuiltInRegistries.ENTITY_TYPE.getKey(state.entityType);
        require(id.toString().equals(s.id)&&sub.model().getClass().getName().equals(s.clazz()),"draw-id-model");
        proof.clazz(sub.model().getClass());
        require(sub.renderType()==sub.model().renderType(s.tex())&&
                sub.renderType()!=sub.model().renderType(W[1-slot].tex()),"draw-texture-binding");
        near(state.x,s.x,"draw-position"); near(state.y,-60,"draw-position"); near(state.z,.5,"draw-position");
        near(state.walkAnimationSpeed,0,"draw-walk"); near(state.walkAnimationPos,0,"draw-walk");
        var top=sub.model().root();
        require(!state.isInvisible&&top.visible&&!top.skipDraw&&top.hasChild("ground")&&top.getAllParts().size()==6,
                "draw-root-model");
        var ground=top.getChild("ground");
        require(ground.visible&&!ground.skipDraw&&ground.hasChild("bone0"),"draw-ground");
        var a=ground.getChild("bone0"); require(a.hasChild("bone1"),"draw-child");
        var b=a.getChild("bone1"); cube(a,4); cube(b,2);
        var boneA=pose(a,s.root(),0); var boneB=pose(b,s.leaf(),s.leafDegrees());
        try(var resource=Minecraft.getInstance().getResourceManager().getResource(s.tex()).orElseThrow().open()){
            String digest=ProductOrigin.hash(resource); require(s.sha().equals(digest),"draw-png-digest");
            records.add(new Sample(age,id.toString(),s.tex().toString(),digest,s.clazz(),state.x,state.y,state.z,
                        boneA,boneB,state.walkAnimationSpeed,state.walkAnimationPos));
        }catch(Exception ex){throw new IllegalStateException("PAIR-PROBE draw-resource",ex);}
    }

    @Override public void runTest(ClientGameTestContext ctx){
        try(var world=ctx.worldBuilder().adjustSettings(settings->{
            settings.setSeed("62231");
            settings.setGameMode(SelectedGameMode.CREATIVE);
            settings.setWorldType(settings.getNormalPresetList().stream()
                .filter(entry->entry.preset().is(WorldPresets.FLAT)).findFirst().orElseThrow());
        }).create()){
            var server=world.getServer();
            server.runCommand("time set noon");
            server.runCommand("weather clear");
            server.runCommand("gamerule minecraft:spawn_mobs false");
            server.runCommand("tp @p 0.5 -60 4.5 180 15");
            world.getConnection().waitForChunksRender();
            world.getConnection().waitForClientboundPackets();
            ctx.runOnClient(m->{
                require(proof==null&&OBS.stream().allMatch(List::isEmpty),"draw-reused-state");
                hinge=BuiltInRegistries.ENTITY_TYPE.getOptional(Identifier.parse(W[0].id())).orElseThrow();
                finch=BuiltInRegistries.ENTITY_TYPE.getOptional(Identifier.parse(W[1].id())).orElseThrow();
                require(hinge!=finch,"draw-aliased-registry");
                proof=ProductOrigin.verify();
            });
            ctx.waitTicks(4);
            ctx.runOnClient(m->require(OBS.stream().allMatch(List::isEmpty),"draw-before-summon"));
            // Keep both authored meshes in one camera/frustum. NoAI is only the
            // visual control; the dedicated server exercises the unmodified AI.
            server.runCommand("summon "+W[0].id()+" -0.5 -60 0.5 {NoAI:1b,Silent:1b}");
            server.runCommand("summon "+W[1].id()+" 1.5 -60 0.5 {NoAI:1b,Silent:1b}");
            ctx.waitFor(m->OBS.get(0).size()==3&&OBS.get(1).size()==3,100);
            ctx.runOnClient(m->{
                try{
                    Files.writeString(Path.of(System.getProperty("bpt.pair.client")), new Gson().toJson(
                        new Receipt(proof.hash,"real-submitted-baked-model-no-framebuffer",List.copyOf(OBS.get(0)),List.copyOf(OBS.get(1)))),
                        StandardOpenOption.CREATE_NEW);
                }catch(IOException e){throw new UncheckedIOException(e);}
            });
        }
    }
}
