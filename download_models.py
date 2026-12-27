"""Download all models into ./models once: Kokoro with its voices and docling's layout model. Afterwards run offline."""
import os

from paper_reader import DOCLING, DOCLING_OK, fetch_models

os.environ["HF_HUB_OFFLINE"] = "0"  # paper_reader blocks downloads once docling has run

from docling.datamodel.pipeline_options import LayoutObjectDetectionOptions
from huggingface_hub import snapshot_download

print("Kokoro:", len(fetch_models()), "English voices")

layout = LayoutObjectDetectionOptions().model_spec
snapshot_download(layout.repo_id, revision=layout.revision, local_dir=DOCLING / layout.repo_id.replace("/", "--"))
DOCLING_OK.touch()
print("docling: layout model in", DOCLING)
