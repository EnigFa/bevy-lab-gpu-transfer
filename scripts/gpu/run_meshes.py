#!/usr/bin/env python3
"""Батч image→3D (Batch MESH) через офіційний Hunyuan3D ComfyUI workflow.

Перетворює UI-граф `hy3d_example_01.json` у API-граф за допомогою
`/object_info`, завантажує REF-зображення через `/upload/image`, підставляє
його в LoadImage і забирає GLB із виходу Hy3DExportMesh.

Запуск на інстансі gpu.ai (веб-консоль):
  python scripts/gpu/run_meshes.py --manifest configs/gpu_batch.json \
      --refs . --out . --url http://127.0.0.1:8188
"""

import argparse
import base64
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

WORKFLOW_URL = (
    "https://raw.githubusercontent.com/kijai/"
    "ComfyUI-Hunyuan3DWrapper/main/example_workflows/hy3d_example_01.json"
)

WIDGET_SCALARS = {"INT", "FLOAT", "STRING", "BOOLEAN"}


class Comfy:
    def __init__(self, url: str, user: str | None = None, password: str | None = None):
        self.url = url.rstrip("/")
        self.headers = {"Content-Type": "application/json"}
        if user is not None:
            token = base64.b64encode(f"{user}:{password}".encode()).decode()
            self.headers["Authorization"] = f"Basic {token}"

    def get_bytes(self, path: str):
        req = urllib.request.Request(self.url + path, headers=self.headers)
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.read()

    def post_json(self, path: str, payload: dict):
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(self.url + path, data=data, headers=self.headers, method="POST")
        with urllib.request.urlopen(req, timeout=180) as r:
            return json.loads(r.read().decode("utf-8"))

    def upload_image(self, path: Path) -> str:
        boundary = "----bevylabBoundary7MA4YWxkTrZu0gW"
        data = path.read_bytes()
        body = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="image"; filename="{path.name}"\r\n'
            "Content-Type: image/png\r\n\r\n"
        ).encode("utf-8") + data + f"\r\n--{boundary}--\r\n".encode("utf-8")
        headers = self.headers.copy()
        headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
        req = urllib.request.Request(self.url + "/upload/image", data=body, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read().decode("utf-8"))["name"]

    def wait_result(self, prompt_id: str, timeout: int = 900):
        t0 = time.time()
        while time.time() - t0 < timeout:
            hist = json.loads(self.get_bytes(f"/history/{prompt_id}").decode("utf-8"))
            if prompt_id in hist:
                return hist[prompt_id]
            time.sleep(3)
        raise TimeoutError(f"prompt {prompt_id} не завершився за {timeout} с")


def is_widget_input(spec) -> bool:
    if not isinstance(spec, list) or not spec:
        return False
    first = spec[0]
    if isinstance(first, list):  # combo / список варіантів
        return True
    if isinstance(first, str):
        return first in WIDGET_SCALARS
    return False


def ui_to_api(wf: dict, object_info: dict) -> dict:
    """Конвертація ComfyUI UI-графа (nodes/links) у flat API-граф /prompt."""
    links = {link[0]: (link[1], link[2]) for link in wf.get("links", [])}
    graph = {}
    for node in wf["nodes"]:
        if node.get("mode", 0) != 0:  # muted / bypassed
            continue
        ct = node["type"]
        if ct not in object_info:
            # UI-only nodes (Note/MarkdownNote) or missing custom nodes
            continue
        nid = str(node["id"])
        inputs = {}
        linked = set()
        for inp in node.get("inputs", []):
            lid = inp.get("link")
            if lid is not None and lid in links:
                oid, oslot = links[lid]
                inputs[inp["name"]] = [str(oid), oslot]
                linked.add(inp["name"])

        schema = object_info.get(ct, {}).get("input", {})
        widget_names = []
        for section in ("required", "optional"):
            for name, spec in schema.get(section, {}).items():
                if name == "control_after_generate" or name in linked:
                    continue
                if is_widget_input(spec):
                    widget_names.append(name)
        values = node.get("widgets_values", [])
        for name, val in zip(widget_names, values):
            inputs[name] = val
        graph[nid] = {"class_type": ct, "inputs": inputs}
    return graph


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", default="configs/gpu_batch.json")
    ap.add_argument("--refs", default=".", help="корінь із assets/generated/refs")
    ap.add_argument("--out", default=".", help="корінь для assets/generated/raw")
    ap.add_argument("--url", default="http://127.0.0.1:8188")
    ap.add_argument("--user", default=None)
    ap.add_argument("--password", default=None)
    ap.add_argument("--workflow", default=None, help="локальний hy3d_example_01.json (інакше завантажиться)")
    ap.add_argument("--only", default="")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    mesh_stage = next(s for s in manifest["stages"] if s["id"] == "MESH")
    ref_stage = next(s for s in manifest["stages"] if s["id"] == "REF")
    parts = ref_stage["items"]
    only = {x.strip() for x in args.only.split(",") if x.strip()}
    if only:
        parts = [p for p in parts if p["id"] in only]
    if args.limit:
        parts = parts[:args.limit]

    if args.workflow:
        wf = json.loads(Path(args.workflow).read_text(encoding="utf-8"))
    else:
        cache = Path(__file__).with_name("hy3d_example_01.json")
        if not cache.exists():
            print("Завантажую офіційний workflow Hunyuan3D...", flush=True)
            cache.write_bytes(urllib.request.urlopen(WORKFLOW_URL, timeout=60).read())
        wf = json.loads(cache.read_text(encoding="utf-8"))

    comfy = Comfy(args.url, args.user, args.password)
    object_info = json.loads(comfy.get_bytes("/object_info").decode("utf-8"))
    template = ui_to_api(wf, object_info)
    load_nodes = [nid for nid, n in template.items() if n["class_type"] == "LoadImage"]
    if not load_nodes:
        raise RuntimeError("У workflow немає LoadImage")

    out_dir = Path(args.out) / mesh_stage["output_dir"]
    out_dir.mkdir(parents=True, exist_ok=True)

    for idx, part in enumerate(parts):
        pid_name = part["id"]
        dst = out_dir / f"{pid_name}.glb"
        if dst.exists() and dst.stat().st_size > 1000:
            print(f"SKIP {pid_name}", flush=True)
            continue
        ref = Path(args.refs) / ref_stage["output_dir"] / pid_name / "three_quarter.png"
        if not ref.exists():
            print(f"MISSING REF: {ref} — пропускаю", flush=True)
            continue

        import copy
        graph = copy.deepcopy(template)
        uploaded = comfy.upload_image(ref)
        for nid in load_nodes:
            graph[nid]["inputs"]["image"] = uploaded
        print(f"GEN [{idx + 1}/{len(parts)}] {pid_name} <- {uploaded}", flush=True)
        resp = comfy.post_json("/prompt", {"prompt": graph})
        hist = comfy.wait_result(resp["prompt_id"])

        glb_rel = None
        for node_out in hist.get("outputs", {}).values():
            for path in node_out.get("glb_path", []):
                if isinstance(path, str) and path.lower().endswith(".glb"):
                    glb_rel = path.replace("\\", "/")
        if not glb_rel:
            print(f"WARN {pid_name}: GLB не знайдено у виходах", flush=True)
            continue
        sub, fname = os.path.split(glb_rel)
        q = f"/view?filename={urllib.parse.quote(fname)}&subfolder={urllib.parse.quote(sub)}&type=output"
        dst.write_bytes(comfy.get_bytes(q))
        print(f"SAVED {dst} ({dst.stat().st_size} bytes)", flush=True)

    print("MESH DONE", flush=True)


if __name__ == "__main__":
    main()
