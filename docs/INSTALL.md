# Installation status and manual setup

Tested deployment platform: Debian 13, Python 3.13, CPU COLMAP 3.10, OpenMVS 2.4.0 and Blender 4.3.2. Other tool versions are not validated. Linux is required (fcntl/process groups); Windows is not a supported runtime.

This is a manual developer setup, not a verified fresh-machine installer. First install the above external tools separately. Check each installed binary's `--help`; do not assume flags are compatible across versions. Keep model tools outside this source tree. OpenMVS requires InterfaceCOLMAP, DensifyPointCloud, ReconstructMesh, RefineMesh and TextureMesh in one tools directory. COLMAP must be installed at /usr/bin/colmap (current application uses that absolute path). No CUDA/ROCm is required for this workflow.

Create the Python venv and install requirements.lock as described in README. Generate your own configuration (never reuse a shared example password):

```sh
mkdir -p "$HOME/.local/share/scan-iteration-lab/tmp"
export SCANLAB_DATA="$HOME/.local/share/scan-iteration-lab"
export SCANLAB_USERNAME=admin
export SCANLAB_TOOLS=/absolute/path/to/openmvs/bin
export SCANLAB_BLENDER=/absolute/path/to/blender
export TMPDIR="$SCANLAB_DATA/tmp"
export OPENBLAS_NUM_THREADS=1
export OMP_NUM_THREADS=4
export MKL_NUM_THREADS=1
export SCANLAB_PASSWORD_HASH="$(python -c 'import getpass; from scanlab.auth import password_hash; print(password_hash(getpass.getpass("New password: ")))')"
export SCANLAB_SESSION_SECRET="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
python -m uvicorn scanlab.api:app --host 127.0.0.1 --port 8081
```

Start `python -m scanlab.worker` in a separate terminal with the **same environment** and venv. Only one worker is supported. Visit http://127.0.0.1:8081 . Persist the generated secret/hash in a private file if restarting services; never commit it. Changing the session secret invalidates sessions.

Keep at least 10 GiB free for computation and at least 4 GiB RAM for the OS. The previous 32 GiB host used a dedicated service user, worker MemoryMax=25G/CPUQuota=400% and separate API limits. Manual commands above do not install cgroup limits: configure equivalent service limits before unattended use. Preserve raw data and failed logs. Stop both processes before a complete SQLite/data backup.

Public HTTPS, multi-user isolation, automatic tool installation and fresh-machine reproduction remain release checklist items. Do not run the old host-specific provisioning scripts from the development workspace on another machine.
