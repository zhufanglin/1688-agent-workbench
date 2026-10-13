#!/usr/bin/env python3
"""Legacy direct generation is disabled in the project Ark skill copy."""
import sys

if __name__ == "__main__":
    print("project_image_approval_required: Use the project Agent conversation and human approval. See references/ark-project-entry.md; this script sends no requests.", file=sys.stderr)
    raise SystemExit(78)
