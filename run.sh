#!/usr/bin/env bash
# Launch Task Timer.
#
# Two environment details matter here:
#
# 1. The system Python is used deliberately. PyGObject (the `gi` module) is installed
#    against /usr/bin/python3; pyenv and virtualenv interpreters cannot see it.
#
# 2. Snap-confined apps (VS Code, Chromium, ...) export GTK_PATH, LD_LIBRARY_PATH and
#    friends pointing inside their own runtime. Launching from such a terminal makes the
#    system Python load the snap's libraries and abort with a glibc symbol error. Those
#    variables are stripped so the app behaves the same however it was started.
set -euo pipefail

cd "$(dirname "$(readlink -f "$0")")"

exec env -u LD_LIBRARY_PATH \
         -u GTK_PATH \
         -u GTK_EXE_PREFIX \
         -u GTK_IM_MODULE_FILE \
         -u GIO_MODULE_DIR \
         -u GSETTINGS_SCHEMA_DIR \
         -u GDK_PIXBUF_MODULE_FILE \
         -u GDK_PIXBUF_MODULEDIR \
         -u LOCPATH \
         -u PYTHONPATH \
         -u PYTHONHOME \
     /usr/bin/python3 -m tasktimer "$@"
