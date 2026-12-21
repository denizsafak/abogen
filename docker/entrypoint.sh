#!/bin/bash
# Entrypoint script for the abogen container

set -e

if command -v nvidia-smi &> /dev/null; then
    echo "NVIDIA Driver detected:"
    nvidia-smi --query-gpu=name,driver_version,memory.total,memory.free --format=csv,noheader 2>/dev/null || echo "  (nvidia-smi query failed)"
else
    echo "No NVIDIA driver detected; audio.cpp will use another available backend or CPU."
fi

# Start the application
exec "$@"
