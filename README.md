# uGard — замедление без рывков в Premiere Pro

Плагин платформы студии [uMarz](https://umarzvision.github.io). Название: *гардиш* (тадж.) — «поворот, возврат», англ. *re-*; **u** — «your».

При замедлении дорисовывает недостающие кадры нейросетью RIFE
(из настоящих пикселей соседних кадров), считает на видеокарте, цвет и качество не трогает.

- Подробно о программе и устройстве: [src/README.md](src/README.md)
- Скачать (после входа): https://umarzvision.github.io/#ugard
- Релизы и обновления лежат на сайте: `https://umarzvision.github.io/ugard/latest.json`

## Сборка релиза
```
cd src
python3 release/build_release.py --notes "что нового"
```
Содержимое `dist/` кладётся в папку `ugard/` репозитория `umarzvision/umarzvision.github.io`.

## Тесты
```
python3 tests/test_engine.py     # движок: точность движения, склейки, пропущенные кадры, цвет, реверс
node tests/test_panel.js         # панель ↔ Python (нужен tests/ext/config.json с toolDir и python)
```
