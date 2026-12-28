# GPU Run Handoff (2026-12-28)

## Мета
Згенерувати на gpu.ai (ComfyUI, RTX 3090, ліміт $1) базові PBR-текстури, REF-еталони та 3D-меші для модульної бази людини (гравець/NPC). Локально: збірка/анімації/інтеграція в Bevy.

## Що вже зроблено (готово і забрано на ПК)
- TEX batch: **19 наборів × 4 PNG = 76 PNG** у `assets/textures/` (albedo/normal/roughness/ao).
  - Час: ~3 хв 22 с за 18 наборів (1 пропущено як вже готовий) ≈ ~11 с/набір.
  - Бекап: `D:\Backups\bevy-lab\assets\textures\` і `E:\Backups\bevy-lab\assets\textures\`.
- REF batch: **45 частин × 2 PNG = 90 PNG** у `assets/generated/refs/`.
  - Час: ~15 хв 24 с за 88 зображень (2 пропущено) ≈ ~10.3 с/зображення.
  - Бекап: `D:\Backups\bevy-lab\assets\generated\refs\` і `E:\Backups\bevy-lab\assets\generated\refs\`.
- Артефакти на ПК: `tex_results.tar.gz`, `ref_results.tar.gz` у корені `bevy-lab` (не видаляти без погодження).

## Не завершено
- MESH batch: **0/45 GLB** (тест `body_athletic` не пройшов).
- Локальна збірка: `scripts/blender/assemble_basis.py`, `scripts/blender/build_authored_anims.py` не написані.
- Нові анімації (88 з черги `configs/anim_clips.json`) не згенеровані.
- Інтеграція в Bevy не зроблена.
- Інстанс `gpu-f98f0c12` (на момент handoff) ще працює/може працювати — потребує зупинки.

## Інстанс (поточний запуск)
- Instance: `gpu-f98f0c12`, `rtx_3090`, `asia-pacific`, on-demand, $0.19/год.
- Auto-terminate: 2026-12-28 21:51:31 (UTC як у API-відповіді), ліміт 4 год.
- Web console: `https://gpu-f98f0c12-term.apps.gpu.ai` (user `gpuai`, пароль у `scripts/gpu/instance.json` — **секрет, не комітити**).
- ComfyUI: `https://gpu-f98f0c12.apps.gpu.ai` (HTTP basic auth той самий).
- SSH-тунель (key-only): `frp.gpu.ai:10705`, user `root` (ключ не додано при створенні).

## Важливі факти про середовище (виявлено сьогодні)
- ComfyUI root: `/opt/ComfyUI` (НЕ `/workspace`).
- Робоча тека для наших скриптів: `/workspace/basis`.
- Ваги мають лежати в `/opt/ComfyUI/models/...` (інакше ComfyUI не бачить).
- ComfyUI процес: `/opt/conda/bin/python3 main.py --listen 0.0.0.0 --port 8188` (cwd `/opt/ComfyUI`).
- Перезапуск: `kill <pid>` і якщо не піднявся сам — `cd /opt/ComfyUI && nohup /opt/conda/bin/python3 main.py --listen 0.0.0.0 --port 8188 > /tmp/comfyui.log 2>&1 &`.
- Передача файлів на інстанс без SSH-ключа: публічний transfer-репо `https://github.com/EnigFa/bevy-lab-gpu-transfer` (raw curl) або копіпаст через base64.
- Передача результатів на ПК: `tar` у `/opt/ComfyUI/output/` → `curl.exe -u gpuai:<pass> -o <file> "https://<id>.apps.gpu.ai/view?filename=<file>"`.

## Помилки сьогодні і як виправлено
1. **deploy_comfyui.ps1 не показав URL/пароль** — credentials з'являються не одразу після create.
   - Фікс: polling `GET /instances/{id}?include=credentials` до 5 хв, додано `-Refresh`. Коміт `783a0f8`.
2. **`instance.json` містить пароль** — ризик витоку.
   - Фікс: додано `scripts/gpu/instance.json` в `.gitignore`. Коміт `5d9749e`.
3. **Ваги скачані в `/workspace/models` замість `/opt/ComfyUI/models`**.
   - Фікс: переносити/кладати одразу в `/opt/ComfyUI/models/checkpoints|vae|diffusion_models`.
4. **HF CDN обрив 97% / stall**.
   - Фікс: `curl --http1.1 -C - --retry 5 --retry-all-errors --speed-limit 100000 --speed-time 30`.
5. **`run_meshes.py` конвертував складний workflow з нодами, яких немає** (`ImageResize+`, rembg, TransparentBGSession+, а також `Reroute/PrimitiveNode/Note` не в object_info).
   - Фікс: встановлено `ComfyUI_essentials` (дає ImageResize+/ImageRemoveBackground+/MaskPreview+/TransparentBGSession+). Для run_meshes.py зроблено мінімальний граф (LoadImage→Hy3DModelLoader→Hy3DGenerateMesh→Hy3DVAEDecode→Hy3DPostprocessMesh→Hy3DExportMesh) без essentials-залежностей. Коміти `adbe1b6`, `34934f1` (bevy-lab) / `e3e3622`, `b07ba71` (transfer repo).
6. **Несумісність моделі Hunyuan3D з цією версією wrapper’а (ГОЛОВНИЙ БЛОКЕР MESH)**.
   - Симптом: `KeyError 'main_image_encoder...q_proj.weight'` у `hy3dgen/shapegen/pipelines.py` (ручне маплення ключів).
   - Причина: скачаний `Kijai/Hunyuan3D-2_safetensors/hunyuan3d-dit-v2-0-fp16.safetensors` має ключі `attention.attention.query/key/value...`, а встановлений wrapper очікує `q_proj/k_proj/v_proj...`.
   - Тимчасовий патч `strict=False` у неправильному файлі (`hy3dshape/.../pipelines.py`) не допоміг (і не міг). Правильний шлях — інший.
   - **Що зробити завтра:** використовувати модель/формат, сумісний з ЦІЄЮ версією wrapper’а. Практичний варіант: завантажити офіційний `tencent/Hunyuan3D-2` (subfolder `hunyuan3d-dit-v2-0`, config.yaml + model.fp16.safetensors) у кеш/шлях, який очікує wrapper, АБО підібрати сумісний safetensors під поточний Kijai-wrapper, АБО зафіксувати версію wrapper’а під Kijai safetensors. Перед MESH зробити маленький smoke-test одного GLB.

## Що зробити завтра (порядок)
1. Запустити інстанс: `./scripts/gpu/deploy_comfyui.ps1` (або `-Refresh` якщо вже є). Переконатися в ліміті $0.21/год.
2. На інстансі виконати bootstrap (див. `scripts/gpu/bootstrap_remote.sh` / transfer repo) — ставить ваги/ноді в `/opt/ComfyUI`.
3. Перевірити `/object_info` (Hy3DGenerateMesh/ExportMesh/ModelLoader + checkpoints/vae).
4. Перевірити/полагодити сумісність Hunyuan3D моделі (див. блокер вище) **до** повного батчу.
5. Тест MESH на 1 частині (`--only body_athletic`) → перевірити GLB > 1MB.
6. Повний MESH 45 частин → архів → скачати на ПК → розпакувати → бекап в D/E Backups.
7. Зупинити інстанс (`-Terminate`), перевірити `/v1/usage`.
8. Локально: assemble/retopo/animations/Bevy integration (окремі кроки).

## Команди зупинки поточного інстансу
```powershell
# з ПК, у папці bevy-lab (потрібен $env:GPUAI_API_KEY)
./scripts/gpu/deploy_comfyui.ps1 -Terminate

# перевірка usage після зупинки
$h=@{Authorization="Bearer $env:GPUAI_API_KEY"}; (Invoke-RestMethod 'https://api.gpu.ai/v1/usage' -Headers $h) | ConvertTo-Json -Depth 6
```
Після terminate: `status` має стати `terminated`, білінг зупиняється.
