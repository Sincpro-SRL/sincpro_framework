"""`write_evidence`: the report of a test run, as a file a person or a CI job keeps."""

from pathlib import Path

from sincpro_framework.test_environment.domain.reports import TestReport


def write_evidence(report: TestReport, folder: Path) -> Path:
    """The report as JSON in `folder`, by the identity of its run; answers the file.

    write_evidence(report, Path("evidence"))   ->  evidence/test-run-9f….json
    """
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{report.test_run.test_run_id}.json"
    path.write_text(report.model_dump_json(indent=2), encoding="utf-8")
    return path
