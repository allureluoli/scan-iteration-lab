# Third-party components

- COLMAP: external executable, BSD; https://colmap.github.io/license.html . Distribution builds may include dependencies with additional terms.
- OpenMVS v2.4.0: external executable, AGPL-3.0; https://github.com/cdcseacave/openMVS/tree/v2.4.0 . Not bundled.
- Blender 4.3.2: external executable; https://www.blender.org/about/license/ . Not bundled.
- Three.js: bundled browser sources, MIT; license retained at scanlab/static/vendor/three/LICENSE. Exact version/integrity recorded in vendor-lock.json.
- Python dependency versions: requirements.lock. Their licenses remain applicable; complete dependency notice inventory is a pre-release checklist item.

No example datasets or derived meshes are bundled. Previous local tests used flowerpot (CC BY-SA 4.0) and statue (CC BY-NC 3.0) datasets. Do not assume their photos or derived renders can be relicensed under this project's source license.

Using the same reconstruction tools as another project is not evidence of copied application code. No whole-repository clone detection audit has been performed.
