# Functional overlap assessment (2026-12-14)

These are subjective product-function overlap ranges, not measured code similarity, capability coverage or quality scores. Ten comparison axes: photo-to-textured-model pipeline; task/progress/logs; 3D inspection/export; local hosting/privacy; browser/API workflow; object-capture focus; photo/camera diagnostics; capture-append-rebuild loop; revision alignment/comparison; resource/deployment model. Scope and implementation differ, so percentages are approximate (at least ±10 percentage points). No full source clone audit was performed; code overlap is unknown for every pair. Shared external dependencies do not imply copied application code.

| Pair | Approximate functional overlap | Main reason |
|---|---|---|
| This project / Meshroom | 40–55% | reconstruction, visualization, workflow; different UI and iteration design |
| This project / WebODM | 35–50% | web tasks/results; aerial/geospatial vs close-range object focus |
| This project / OpenScanCloud | 25–40% | upload/status/download; public repo does not establish complete backend parity |
| This project / Photogram3D | 50–65% | same COLMAP/OpenMVS chain and object workflow; Blender addon vs web revision workflow |
| Meshroom / WebODM | 35–50% | reconstruction/results; desktop graph vs aerial web product |
| Meshroom / OpenScanCloud | 20–35% | broad photo reconstruction outcome; public implementation scope differs |
| Meshroom / Photogram3D | 50–65% | desktop object reconstruction/cameras; different pipeline host and tools |
| WebODM / OpenScanCloud | 35–50% | submit/process/retrieve workflow; hosting and deliverables differ |
| WebODM / Photogram3D | 30–45% | reconstruction/export; geospatial web vs Blender object workflows |
| OpenScanCloud / Photogram3D | 25–40% | object-photo reconstruction outcome; cloud API vs local addon |

Sources reviewed: [Meshroom](https://github.com/alicevision/Meshroom), [WebODM](https://github.com/WebODM/WebODM), [OpenScanCloud](https://github.com/OpenScan-org/OpenScanCloud), [Photogram3D](https://github.com/IuriiKruglov/Photogram3D).

Meshroom documents node caching, logs/statistics and 2D/3D viewers. WebODM documents aerial/georeferenced products and web deployment. OpenScanCloud publishes uploader/API documentation; private/backend implementation cannot be inferred from those docs. Photogram3D documents COLMAP/OpenMVS, Blender integration, camera corrections and new runs, so iteration is not unique to this project. The proposed distinction is the integrated self-hosted browser capture-diagnose-append-compare-export workflow, not novel SfM/MVS or a claim of first invention.
