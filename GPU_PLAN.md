# ПЛАН ГЕНЕРАЦІЇ ДЛЯ gpu.ai (моделі, анімації, текстури)

> Оновлено: 2026-12-28
> Машиночитаний маніфест: `configs/gpu_batch.json`
> Черга анімацій: `configs/anim_clips.json`

Принцип: **gpu.ai генерує модульні 3D-частини й PBR-текстури**, а риг,
анімації, збірка й інтеграція робиться локально в Blender/Bevy. Так GPU
не витрачається на «цілого солдата однією генерацією», якого неможливо
анімувати й міняти шматками.

## 0. Що вже є й що залишилось

| Шар | Стан |
|---|---|
| Канонічний 24-кістковий риг (Grab3D CC0) | ✅ `soldier_rigged.glb` |
| 5 CMU-кліпів (`walk`, `run`, `idle`, `sneak`, `hobble`) | ✅ `soldier_base.glb` |
| Решта анімацій (88 кліп-інстансів: 26 базових + 62 під 5 класів зброї) | ⏳ черга нижче |
| Модульні GPU-моделі (людина/одяг/спорядження/зброя/предмети) | ⏳ Batch REF + MESH |
| PBR-текстури | ⏳ Batch TEX |
| Інтеграція в гру (гравець + NPC, один AnimationGraph) | ⏳ |

## 1. Параметри інстансу gpu.ai

```
gpu_type:            rtx_3090  (24 ГБ)
region:              asia-pacific
tier:                on_demand
template_id:         comfyui   (порт 8188, веб-консоль <id>-term.apps.gpu.ai)
max_price_per_hour:  0.21      (жива ціна від $0.20/год, 6 шт. на 2026-12-28)
viewed_price_per_hour: 0.21    (відмова, якщо ціна при запуску > $0.21)
max_total_usd:       1.00      (жорсткий бюджет на всю генерацію)
auto_terminate_hours: 4        (4 × $0.21 = $0.84 < $1, автостоп навіть без нас)
dashboard spending limit: $1   (додатково в gpu.ai → Billing → Spending limit)
```

Auto-select **не використовуємо** (візьме 16 ГБ A4000 — тісно для SDXL + 3D).
Окремого API для ліміта організації немає: $1 ставиться в дашборді, а
`max_price_per_hour` + `auto_terminate_hours` + `viewed_price_per_hour`
гарантують ≤ $0.84 навіть за одного запуску. Після кожного батчу дивимось
`GET /v1/usage` і зупиняємо інстанс одразу після витягу MESH.
Хелпер: `scripts/gpu/deploy_comfyui.ps1`. Ваги в шаблон не входять —
завантажуємо у веб-консолі після старту.

### Ваги (завантажити після deploy, до першого батчу)

| Модель | Призначення | Ліцензія |
|---|---|---|
| `sd_xl_base_1.0.safetensors` | TEX + REF (базова генерація) | Stability AI Community License (фіксуємо в `docs/CREDITS.md`) |
| `sdxl_vae.safetensors` (`madebyollin/sdxl-vae-fp16-fix`) | стабільні тайлінг-текстури | MIT |
| `kijai/ComfyUI-Hunyuan3DWrapper` + ваги `Kijai/Hunyuan3D-2_safetensors` | image→3D, PBR-меші модулів | Tencent Hunyuan Community License |
| `TRELLIS` (альтернатива для дрібних модулів) | image→3D, швидкий mesh | MIT (перевірити ваги на релізі) |

FLUX.1 [dev] не беремо (некомерційна ліцензія).
Перед стартом: `gpu templates get comfyui` + `GET /v1/models?modality=image`
(потрібен ключ), перевірити `user_overridable` ключі й наявні ноди через
`GET /object_info` ComfyUI.

### Точні команди налаштування (у веб-консолі інстансу)

```bash
cd "$(pwd)"
mkdir -p models/checkpoints models/vae models/diffusion_models custom_nodes
curl -L -o models/checkpoints/sd_xl_base_1.0.safetensors \
  https://huggingface.co/stabilityai/stable-diffusion-xl-base-1.0/resolve/main/sd_xl_base_1.0.safetensors
curl -L -o models/vae/sdxl_vae.safetensors \
  https://huggingface.co/madebyollin/sdxl-vae-fp16-fix/resolve/main/sdxl_vae.safetensors
git clone https://github.com/kijai/ComfyUI-Hunyuan3DWrapper.git custom_nodes/ComfyUI-Hunyuan3DWrapper
pip install -r custom_nodes/ComfyUI-Hunyuan3DWrapper/requirements.txt
# ваги Hunyuan3D (diffusers-частина підвантажиться автоматично з першим запуском):
# https://huggingface.co/Kijai/Hunyuan3D-2_safetensors -> models/diffusion_models/
# потім перезапустити ComfyUI та перевірити /object_info
```

### Точні команди запуску трьох батчів

```bash
python scripts/gpu/run_textures.py --stage TEX --manifest configs/gpu_batch.json --out . --url http://127.0.0.1:8188
python scripts/gpu/run_textures.py --stage REF --manifest configs/gpu_batch.json --out . --url http://127.0.0.1:8188
python scripts/gpu/run_meshes.py  --manifest configs/gpu_batch.json --refs . --out . --url http://127.0.0.1:8188
```

## 2. Batch TEX — безшовні PBR-текстури (19 наборів × 3 мапи)

Генерація: SDXL 1.0, 1024×1024, tileable latents + дзеркальне зшивання,
далі похідні `normal / roughness / AO` із висоти.
Промпти й вихідні імена — у `configs/gpu_batch.json`, секція `TEX`.
Раннер: `scripts/gpu/run_textures.py` (виконується на інстансі через
веб-консоль, `/prompt` API ComfyUI).

| Група | Набори |
|---|---|
| Камуфляж (4) | `camo_woodland`, `camo_desert`, `camo_urban`, `camo_night` |
| Тканина (2) | `fabric_cordura_olive`, `fabric_uniform_ripstop` |
| Шкіра (3) | `skin_face_a`, `skin_face_b`, `skin_hands` |
| Зброя/метал/полімер (3) | `metal_gunmetal_phosphated`, `metal_wear_steel`, `polymer_stippled` |
| Спорядження (2) | `leather_boots`, `rubber_sole` |
| Світ/предмети (5) | `concrete_wall`, `rusty_metal`, `wood_crate`, `dirt_ground`, `asphalt` |

Вихід: `assets/textures/<set>/{albedo,normal,roughness,ao}.png`.
Критерій прийняття: шви на стику не видно, немає тексту/водяних знаків,
альбедо без різких світлових градієнтів (flat lighting), 1024².

## 3. Batch REF — еталонні зображення для 3D (39 частин × 2 ракурси)

Генерація: SDXL 1.0, 1024×1024, «clean studio orthographic front + 3/4 view,
neutral grey background, single isolated object, no text», щоб image→3D
не тягнув фон і тіні.

| Група | Частини | Кількість |
|---|---|---|
| Тіло людини | `body_athletic`, `body_slim`, `body_heavy`, `torso_upper`, `arms_pair`, `legs_pair`, `hands_pair`, `head_face_a`, `head_face_b`, `head_face_c`, `head_face_d` | 11 |
| Одяг | `uniform_jacket`, `uniform_pants`, `tactical_shirt`, `field_cap` | 4 |
| Спорядження | `helmet_fast`, `helmet_pasgt`, `plate_carrier`, `chest_rig`, `backpack`, `pouch_set`, `belt_tactical`, `knee_pads`, `combat_boots`, `tactical_gloves`, `balaclava` | 11 |
| Зброя (5 класів) | `pistol`, `smg`, `assault_rifle`, `shotgun`, `sniper_rifle` | 5 |
| Модулі зброї | `magazine_rifle`, `magazine_pistol`, `optic_holo`, `optic_scope`, `suppressor`, `foregrip`, `stock` | 7 |
| Предмети | `ammo_box`, `loose_rounds`, `grenade`, `medkit`, `bandage`, `wood_crate`, `keycard` | 7 |

Загалом **45 частин** × 2 ракурси = 90 рефів.
Вихід: `assets/generated/refs/<part>/{front,three_quarter}.png`.

## 4. Batch MESH — image→3D на gpu.ai (45 частин)

Двигун: Hunyuan3D-2.1 (основні модулі) / TRELLIS (дрібні модулі й предмети).
Вихід сирий: `assets/generated/raw/<part>.glb`.
Після генерації **локально в Blender** (не в GPU-білінгу):
1. Decimate/retopo; для тіла — перебудова під 24 кістки канонічного ригу;
2. UV-розгортка + призначення PBR з Batch TEX;
3. Жорстка прив'язка спорядження до кісток (`Head`, `Spine02`, `Hips`, `Foot`,
   `Hand`), рухомі частини зброї (затвор, магазин, курок) — окремі вузли;
4. Експорт у `assets/models/basis/<part>.glb`, перевірка `glb_info.exe`
   (габарити в метрах, нульова точка, напрямок).

Орієнтир часу: ~30–90 с на частину → **~40–60 хв** GPU-часу на 45 частин.

## 5. Анімації — локальна черга (не вимагає gpu.ai)

Повний список із джерелами й типами шарів — `configs/anim_clips.json`
(88 нових кліп-інстансів + 5 готових = **93**). Групи:

| Група | Кліпи | Джерело |
|---|---|---|
| Локомоція | `sprint`, `jump_start`, `jump_air`, `jump_land`, `crouch_idle`, `crouch_turn`, `crouch_walk`, `crawl_idle`, `crawl_forward`, `crawl_turn`, `death_front`, `death_back`, `hit_react`, `vault`, `stumble`, `wounded_walk` | CMU 09_10 / 118 / 127 / 128 / 139 + авторські (присід-ходьба, повзання) |
| Взаємодія | `door_open`, `door_close`, `crate_open`, `drawer_open`, `loot_pickup`, `medkit_use`, `throw_grenade`, `melee` | CMU 79 / 77 / 40 + авторські |
| Зброя ×5 класів | `hold_idle`, `aim_hip`, `aim_ads`, `fire_recoil`, `reload_mag_out`, `reload_mag_in`, `reload_chamber`, `reload_shell_insert` (дробовик), `weapon_switch`, `inspect` | авторські upper-body additive (канали тільки `Hips/Spine*/neck/Head + руки`) |

Збірка: `scripts/blender/build_base_anim.py` (mocap) + новий
`scripts/blender/build_authored_anims.py` (авторські позы/цикли) →
один `soldier_animations.glb` із іменованими кліпами.
У Bevy: `AnimationGraph` = Blend (локомоція) + Add (upper-body зброя/дії),
**один граф для гравця й NPC**.

## 6. Порядок виконання (ворота між етапами)

1. Отримати `gpuai_live_…` + явне підтвердження витрат → `deploy_comfyui.ps1`.
2. `gpu templates get comfyui`, завантажити ваги у веб-консолі, перевірити
   `/object_info` (наявні ноди Hunyuan3D/TRELLIS, точні імена).
3. **TEX**: запустити `run_textures.py`, витягнути 19 наборів у
   `assets/textures/`; перевірити безшовність і відсутність артефактів.
4. **REF**: згенерувати 45×2 рефів, відсіяти погані (фон, зайві кінцівки).
5. **MESH**: `python scripts/gpu/run_meshes.py --manifest configs/gpu_batch.json --refs . --out . --url http://127.0.0.1:8188` (використовує офіційний `hy3d_example_01.json`, конвертує його через `/object_info`, завантажує реф і забирає GLB).
6. **Локально**: retopo/скін/прив'язка до 24 кісток, PBR-матеріали, збірка
   `assets/models/basis/`.
7. **Локально**: 59 анімацій → `soldier_animations.glb`, `configs/anim_clips.json`.
8. **Bevy**: підключити нову базу замість `soldier_clean.glb`, спільний граф
   для гравця+NPC, attach-сокети зброї/спорядження, смокі-тест `LAB_AUTORAID=1` 12 с.
9. `DELETE /v1/instances/{id}` + перевірка `status == terminated`, бекапи,
   `git add/commit/push`.

## 7. Оцінка витрат і ризиків

| Етап | GPU-час (rtx_3090 @ $0.20/год) | Оцінка |
|---|---|---|
| TEX (57+ зобр.) | ~10 хв | ~$0.03 |
| REF (90 зобр.) | ~10 хв | ~$0.03 |
| MESH (45 частин) | ~40–60 хв | ~$0.15–0.25 |
| **Разом за 1 запуск** | **~1–1.5 год** | **~$0.25–0.35** (жорсткий бюджет $1, автостоп на $0.84 / 4 год) |

Ризики:
- Hunyuan3D-2.1/TRELLIS можуть бути відсутні в шаблоні `comfyui` →
  встановлюємо custom nodes у веб-консолі або використовуємо A1111/InvokeAI
  для TEX/REF + локальний 3D-пайплайн; перевіряємо до запуску MESH.
- image→3D часто дає грубий меш для тонких деталей (оптика, магазин) →
  такі модулі моделюємо процедурно в Blender, а не в GPU.
- Комерційна ліцензія ваг → фіксуємо в `docs/CREDITS.md` перед релізом.
