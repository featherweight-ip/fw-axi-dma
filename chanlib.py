"""Where the channel library is: `rv_if` and `rv_slot`, in fw-hdl-spec. Every check takes the path from here."""
import os
from pathlib import Path

RV_IF = Path(os.environ.get("IVPM_PACKAGES", Path(__file__).resolve().parent / "packages")).resolve() / "fw-hdl-spec/modules/rv_if.sv"
