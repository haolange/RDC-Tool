#!/usr/bin/env bash
# Builds the multipass sample, checks every variant with Vulkan validation, records the
# tests/fixtures/multipass_<variant>.rdc captures and replays them. See ../README.md.
set -euo pipefail

: "${RENDERDOC_LIB_DIR:?directory holding librenderdoc.so, renderdoc.so and renderdoc_capture.json}"
: "${RENDERDOCCMD:?renderdoccmd of the same build}"
: "${RENDERDOC_APP_INCLUDE:?directory holding renderdoc_app.h}"
: "${PYTHON:?interpreter matching the renderdoc.so binding}"
: "${VK_ICD_FILENAMES:?lavapipe ICD JSON}"
unset VK_DRIVER_FILES

source_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
variants=(good wrong_texture nan wrong_blend redundant_pass overdraw no_labels)

g++ -std=c++17 -O1 -Wall -Wextra -Wno-missing-field-initializers -I"$RENDERDOC_APP_INCLUDE" \
    "$source_dir/multipass.cpp" -o "$work/multipass" -lvulkan -ldl

# Each set holds the whole frame's SPIR-V. Sources are preprocessed first, so the text embedded by -g is only the
# code that runs: no comments and no #ifdef branch that would reveal another variant's defect.
compile_set() {
    local out="$work/$1" shader
    mkdir "$out"
    for shader in light_cull.comp shadow.vert gbuffer.vert gbuffer.frag lighting.comp transparent.vert \
        transparent.frag fullscreen.vert bloom_down.frag bloom_up.frag composite.frag; do
        (cd "$source_dir" && glslangValidator -E "${@:2}" "$shader") >"$out/$shader"
        (cd "$out" && glslangValidator --quiet -V -g "$shader" -o "$shader.spv" &&
            spirv-val --target-env vulkan1.1 "$shader.spv")
    done
}
compile_set spv
compile_set spv_nan -DNAN_FAULT
compile_set spv_overdraw -DOVERDRAW
shaders() {
    case "$1" in
        nan | overdraw) echo "$work/spv_$1" ;;
        *) echo "$work/spv" ;;
    esac
}

for variant in "${variants[@]}"; do
    "$work/multipass" --variant "$variant" --shaders "$(shaders "$variant")" --validate
done

# Register the capture layer of this RenderDoc build for the recording runs only.
mkdir -p "$work/data/vulkan/implicit_layer.d"
sed "s|\"library_path\": \"[^\"]*\"|\"library_path\": \"$RENDERDOC_LIB_DIR/librenderdoc.so\"|" \
    "$RENDERDOC_LIB_DIR/renderdoc_capture.json" >"$work/data/vulkan/implicit_layer.d/renderdoc_capture.json"
for variant in "${variants[@]}"; do
    XDG_DATA_HOME="$work/data" ENABLE_VULKAN_RENDERDOC_CAPTURE=1 \
        "$work/multipass" --variant "$variant" --shaders "$(shaders "$variant")" --capture "$work/$variant"
    # The application API writes LZ4 sections; re-saving with Zstandard halves the fixture size.
    LD_LIBRARY_PATH="$RENDERDOC_LIB_DIR" "$RENDERDOCCMD" convert -f "$work/$variant"_*.rdc \
        -o "$source_dir/../multipass_$variant.rdc" -c rdc
done

# Replay: print the action list, check names and report ldr_output / hdr_color numbers. Writes nothing.
LD_LIBRARY_PATH="$RENDERDOC_LIB_DIR" "$PYTHON" - "$source_dir/.." "$RENDERDOC_LIB_DIR" "${variants[@]}" <<'PY'
import struct, sys
fixtures, library, variants = sys.argv[1], sys.argv[2], sys.argv[3:]
sys.path.insert(0, library)
import renderdoc as rd

NAMES = {"frame_ubo", "lights", "light_list", "transparent_args", "readback_buffer", "shadow_map",
         "gbuffer_albedo", "gbuffer_normal", "scene_depth", "hdr_color", "bloom_chain", "ldr_output",
         "history", "tex_ground", "tex_cube_a", "tex_cube_b"}
KINDS = rd.ActionFlags.Drawcall | rd.ActionFlags.Dispatch | rd.ActionFlags.Copy

def leaves(actions, label=""):
    for action in actions:
        if action.flags & rd.ActionFlags.PushMarker:
            yield from leaves(action.children, action.customName)
        else:
            yield action, label
            yield from leaves(action.children, label)

def read(controller, texture, mip=0):
    sub = rd.Subresource(mip, 0, 0)
    return controller.GetTextureData(texture, sub)

def final_output(controller, texture, actions):
    """ldr_output bytes at the end of the frame."""
    controller.SetFrameEvent(actions[-1][0].eventId, True)
    return read(controller, texture)

def nan_box(data, size):
    values = struct.unpack("<%de" % (len(data) // 2), data)
    hits = [(i // 4 % size, i // 4 // size) for i, v in enumerate(values) if v != v]
    pixels = sorted(set(hits))
    if not pixels:
        return 0, None
    xs, ys = [p[0] for p in pixels], [p[1] for p in pixels]
    return len(pixels), [min(xs), min(ys), max(xs), max(ys)]

def difference(a, b):
    pixels = [i // 4 for i in range(0, len(a), 4) if a[i:i + 3] != b[i:i + 3]]
    if not pixels:
        return "identical"
    xs, ys = [p % 256 for p in pixels], [p // 256 for p in pixels]
    deltas = [abs(x - y) for x, y in zip(a, b)]
    return "%d pixels, box %s, max %d, mean %.3f" % (
        len(pixels), [min(xs), min(ys), max(xs), max(ys)], max(deltas), sum(deltas) / (len(a) * 3 / 4))

rd.InitialiseReplay(rd.GlobalEnvironment(), [])
reference = None
try:
    for variant in variants:
        capture = rd.OpenCaptureFile()
        status = capture.OpenFile(f"{fixtures}/multipass_{variant}.rdc", "", None)
        assert status.OK(), (variant, status.Message())
        status, controller = capture.OpenCapture(rd.ReplayOptions(), None)
        assert status.OK(), (variant, status.Message())
        try:
            structured = controller.GetStructuredFile()
            actions = [(a, label) for a, label in leaves(controller.GetRootActions()) if a.flags & KINDS]
            names = {r.resourceId: r.name for r in controller.GetResources()}
            missing = NAMES - set(names.values())
            textures = {names[t.resourceId]: t.resourceId for t in controller.GetTextures()}
            print(f"== {variant}: {len(actions)} draws/dispatches/copies, missing names {len(missing)}")
            for action, label in actions:
                print(f"   EID {action.eventId:3d} {label or '-':12s} {action.GetName(structured)}"
                      f" instances={action.numInstances}")
            if variant == "no_labels":
                assert missing == NAMES, "no_labels still carries names"
                # Without names, ldr_output is the source of the last copy.
                ldr = actions[-1][0].copySource
            else:
                # A capture only keeps referenced resources: nothing binds tex_cube_a in wrong_texture.
                assert missing == ({"tex_cube_a"} if variant == "wrong_texture" else set()), missing
                ldr = textures["ldr_output"]
                assert ("debug_blur" in textures) == (variant == "redundant_pass")
            output = final_output(controller, ldr, actions)
            if reference is None:
                reference = output
            center, corner = ((128 * 256 + 128) * 4, 0)
            print(f"   ldr_output center {list(output[center:center + 4])} corner {list(output[corner:corner + 4])}")
            print(f"   ldr_output vs good: {difference(reference, output)}")
            if variant != "no_labels":
                for resource, size, mips in (("hdr_color", 256, 1), ("bloom_chain", 128, 4)):
                    for mip in range(mips):
                        count, box = nan_box(read(controller, textures[resource], mip), size >> mip)
                        if count:
                            print(f"   NaN in {resource} mip {mip}: {count} pixels, box {box}")
        finally:
            controller.Shutdown()
            capture.Shutdown()
finally:
    rd.ShutdownReplay()
PY

for variant in "${variants[@]}"; do
    (cd "$source_dir/.." && stat -c '%n %s' "multipass_$variant.rdc" && sha256sum "multipass_$variant.rdc")
done
