"""Exercise the same export freshness check used by the LLVM target build."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


class BuildManifestTests(unittest.TestCase):
    def test_configure_with_intact_changed_and_missing_proofs(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            manifest = Path("backend/generated/manifest.json")
            export = json.loads((ROOT / manifest).read_text())
            target = Path("backend/LC2K")
            inputs = set(export["files"]) | {manifest, target / "LC2KGeneratedConfig.h.in"}
            inputs.update(p.relative_to(ROOT) for p in (ROOT / target).glob("*.cmake"))
            inputs.add(Path("backend/tools/check_generated_export.py"))
            for source in inputs:
                destination = project / source
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / source, destination)
            (project / "CMakeLists.txt").write_text(
                'cmake_minimum_required(VERSION 3.20)\n'
                'project(CheckLC2KExport NONE)\n'
                'set(LC2K_REAL_SOURCE "${CMAKE_CURRENT_SOURCE_DIR}/backend/LC2K")\n'
                'include("${LC2K_REAL_SOURCE}/LC2KGeneratedRules.cmake")\n')
            build = project / "build"

            def check_enabled(expected, structured=None):
                subprocess.run(["cmake", "-S", str(project), "-B", str(build),
                                f"-DPython3_EXECUTABLE={sys.executable}"], check=True,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
                config = (build / "LC2KGeneratedConfig.h").read_text().splitlines()
                self.assertIn(f"#define LC2K_GENERATED_RULES_VALID {int(expected)}", config)
                structured = expected if structured is None else structured
                self.assertIn(f"#define LC2K_STRUCTURED_MUL_VALID {int(structured)}", config)

            check_enabled(True)
            wrong_count = {**export, "candidate_count": export["candidate_count"] - 1}
            (project / manifest).write_text(json.dumps(wrong_count))
            check_enabled(False)
            shutil.copyfile(ROOT / manifest, project / manifest)
            and_id = export["selected"]["and"]["candidate_id"]
            query = project / f"recipes/generated/queries/{and_id}.smt2"
            query.write_text("(assert false)\n(check-sat)\n")
            check_enabled(False)
            omitted = json.loads((project / manifest).read_text())
            del omitted["files"][query.relative_to(project).as_posix()]
            (project / manifest).write_text(json.dumps(omitted))
            check_enabled(False)
            shutil.copyfile(ROOT / manifest, project / manifest)
            shutil.copyfile(ROOT / query.relative_to(project), query)
            modified = json.loads((project / manifest).read_text())
            modified["structured"]["component_candidates"]["and"] = "0" * 64
            (project / manifest).write_text(json.dumps(modified))
            check_enabled(True, structured=False)
            shutil.copyfile(ROOT / manifest, project / manifest)
            proof = project / export["structured"]["proof_path"]
            proof.unlink()
            check_enabled(False)
            (project / manifest).unlink()
            check_enabled(False)
