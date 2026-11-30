"""Native ModelPart polygon source for directed face UVs (see geometry_uv)."""

SOURCE = """\
package bedrockport.entitypreview;

import java.util.EnumMap;
import java.util.Map;
import net.minecraft.client.model.geom.ModelPart;
import net.minecraft.core.Direction;
import org.joml.Vector3f;

final class PreviewFaces {
    static ModelPart.Cube bake(float[] origin, float[] size, float inflate,
                               Map<String, float[]> faces, int width, int height) {
        var directions = new EnumMap<Direction, float[]>(Direction.class);
        faces.forEach((name, uv) -> directions.put(Direction.valueOf(name.toUpperCase(java.util.Locale.ROOT)), uv));
        // The 26.3 Cube constructor allocates the exact polygon count; replace
        // each box-net polygon before the cube becomes part of the model.
        var cube = new ModelPart.Cube(0, 0, origin[0], origin[1], origin[2],
            size[0], size[1], size[2], inflate, inflate, inflate, false, width, height, directions.keySet());
        float[] lo = {origin[0] - inflate, origin[1] - inflate, origin[2] - inflate};
        float[] hi = {origin[0] + size[0] + inflate, origin[1] + size[1] + inflate, origin[2] + size[2] + inflate};
        int index = 0;
        for (var entry : directions.entrySet()) {
            var direction = entry.getKey();
            int[] corners = switch (direction) {
                case NORTH -> new int[] {0, 2, 3, 1};
                case SOUTH -> new int[] {5, 7, 6, 4};
                case EAST  -> new int[] {1, 3, 7, 5};
                case WEST  -> new int[] {4, 6, 2, 0};
                case UP    -> new int[] {1, 5, 4, 0};
                case DOWN  -> new int[] {7, 3, 2, 6};
            };
            float[] uv = entry.getValue();
            var vertices = new ModelPart.Vertex[4];
            for (int i = 0; i < 4; i++) {
                int corner = corners[i];
                vertices[i] = new ModelPart.Vertex(
                    (corner & 1) == 0 ? lo[0] : hi[0], (corner & 2) == 0 ? lo[1] : hi[1],
                    (corner & 4) == 0 ? lo[2] : hi[2], uv[i < 2 ? 0 : 2] / width,
                    uv[i == 0 || i == 3 ? 1 : 3] / height);
            }
            // Model-space Y points down: the up face is at low Y.
            cube.polygons[index++] = new ModelPart.Polygon(vertices,
                new Vector3f(direction.getStepX(), -direction.getStepY(), direction.getStepZ()));
        }
        return cube;
    }
}
"""
