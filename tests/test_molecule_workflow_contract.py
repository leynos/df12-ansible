"""Contract tests for the Molecule workflow's locked execution environment.

`.github/workflows/molecule.yml` is where the lane states which toolchain a run
will resolve: the job's interpreter version, the driver each step selects, the
record taken of the executed environment, and the files each cache generation
is keyed on. Those statements are what make CI's evidence describe the versions
a scenario ran with, so each is pinned here rather than left to the Makefile
contracts, which read the recipes the workflow calls and not the workflow
itself.

The Makefile half of the same subject -- the runner variables, the locked
projects' manifests and the scenario defaults -- stays in
`tests/test_molecule_uv_runner.py`. The resolution comparison between the
recorder and the gate's runner is in
`tests/test_molecule_toolchain_record_contract.py`.

See docs/developers-guide.md, "The Molecule toolchain".
"""

from __future__ import annotations

import yaml  # type: ignore[import-untyped]  # PyYAML has no type information.
from coderabbit_cli_test_utils import MAKEFILE, REPO_ROOT

MOLECULE_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "molecule.yml"
MOLECULE_PYTHON_VERSION = "3.12"
# The driver each CI step selects. The lane exercises Podman only, and the job
# declares it per step rather than once at job level so a Docker arm cannot be
# introduced by editing a shared variable and leaving the steps unexamined.
MOLECULE_DRIVER_SELECTED = "podman"
MOLECULE_LOG_ARTIFACT_NAME = (
    "molecule-logs-${{ github.run_id }}-${{ github.run_attempt }}"
)
MOLECULE_LOG_ARTIFACT_PATH = (
    "/tmp/molecule-logs/ci-${{ github.run_id }}-${{ github.run_attempt }}"  # ruff: ignore[hardcoded-temp-file] - workflow contract path, not filesystem use.
)

# The files whose contents decide what each cache generation holds. The two
# toolchain projects appear in the gate-store key because `molecule-toolchain`
# materializes both resolutions into that one store; `requirements.yml` appears
# in both because it pins the collections the tooling owner caches and the
# Galaxy install the gate store pays for.
EXPECTED_GATE_KEY_HASHES = (
    "Makefile",
    "ansible/requirements.yml",
    "tools/molecule/pyproject.toml",
    "tools/molecule/uv.lock",
    "tools/molecule-bdd/pyproject.toml",
    "tools/molecule-bdd/uv.lock",
)
EXPECTED_TOOLING_KEY_HASHES = (
    "ansible/requirements.yml",
    "tools/molecule/pyproject.toml",
    "tools/molecule/uv.lock",
)


def test_molecule_toolchain_record_uses_the_gate_runner() -> None:
    """The toolchain is read from the environment the scenarios ran in.

    The gate resolves its interpreter through the locked project, so a record
    taken from the system interpreter would name versions the scenarios never
    used. The step therefore launches through a locked project too, and the
    property that makes the two records comparable -- that both read *one*
    committed resolution rather than two lists that happen to agree -- is held
    by ``tests/test_molecule_toolchain_record_contract.py``, which compares the
    recorder against the Makefile's own runner variable. What is pinned here is
    the step's own shape: which locked project it names, and that it reaches it
    without a shell prefix that would leak into its children.
    """
    workflow = yaml.safe_load(MOLECULE_WORKFLOW.read_text(encoding="utf-8"))
    steps = workflow["jobs"]["rocky10-podman"]["steps"]
    record_step = next(
        step for step in steps if step["name"] == "Record the executed toolchain"
    )
    makefile_text = MAKEFILE.read_text(encoding="utf-8")

    command = record_step["run"]
    assert "--locked" in command and "--project" in command, (
        "the record must be taken through a locked project, not an interpreter "
        "resolved beside the lock"
    )
    assert "scripts/molecule_toolchain_record.py" in command, (
        "the step must run the recorder"
    )
    assert "--no-project" not in command, (
        "a --no-project recorder resolves from whatever environment it is "
        "launched in, which is not the one the scenarios ran"
    )
    # The driver is selected as the locked project's extra, exactly as the
    # gate's runner selects it. A literal plugin requirement here would be a
    # second, unpinned statement of the same choice.
    assert f"--extra {MOLECULE_DRIVER_SELECTED}" in command, (
        f"the recorder must pass the {MOLECULE_DRIVER_SELECTED} driver as the "
        "locked project's extra, as the gate's runner does"
    )
    # The managed-interpreter preference is declared in the locked project's
    # manifest. Set on the step it would be exported to every process the
    # recorder launches, which is the same leak the scenario step forbids.
    assert "UV_PYTHON_PREFERENCE" not in record_step.get("env", {}), (
        "the managed-interpreter preference belongs in the locked project's "
        "manifest, not on the step"
    )
    # The store is shared with the gate rather than re-derived, so the step
    # adds no second cache to the lane.
    assert record_step["env"]["UV_CACHE_DIR"] == ".uv-cache", (
        "the recorder must resolve into the gate's own store"
    )
    assert "--with" not in command, (
        "a --with list is re-resolved on every run and is anchored to no "
        "committed file; the lock supplies the toolchain instead"
    )
    assert "--with 'molecule-plugins" not in makefile_text, (
        "an unpinned driver requirement reintroduces the resolution this lock removes"
    )


def test_molecule_workflow_exports_managed_python_preference() -> None:
    """CI's scenario step must select the driver, and leak no preference.

    The preference moved into the locked projects' manifests, so it is asserted
    there by ``test_podman_molecule_runner_uses_managed_python``. What this
    contract keeps is the inverse: the step must not reintroduce it as a step
    variable, which would leak into the scripts and suites the step launches.
    """
    workflow = yaml.safe_load(MOLECULE_WORKFLOW.read_text(encoding="utf-8"))
    run_molecule_step = next(
        step
        for step in workflow["jobs"]["rocky10-podman"]["steps"]
        if step["name"] == "Run Molecule scenarios"
    )

    assert "UV_PYTHON_PREFERENCE" not in run_molecule_step["env"], (
        "the managed-interpreter preference belongs in the locked projects' "
        "manifests; set on the step it is inherited by every child process, "
        "and a child that passes an explicit interpreter flag then has uv "
        "refuse the combination"
    )
    assert run_molecule_step["env"]["MOLECULE_DRIVER"] == "podman", (
        "the scenario step must select the driver extra it materializes"
    )


def test_molecule_workflow_retains_run_specific_scenario_logs() -> None:
    """Failed CI runs must upload retained scheduler logs for diagnosis."""
    workflow = yaml.safe_load(MOLECULE_WORKFLOW.read_text(encoding="utf-8"))
    steps = workflow["jobs"]["rocky10-podman"]["steps"]
    run_index = next(
        index
        for index, step in enumerate(steps)
        if step["name"] == "Run Molecule scenarios"
    )
    artifact_index = next(
        index
        for index, step in enumerate(steps)
        if step["name"] == "Upload Molecule scenario logs"
    )
    artifact_step = steps[artifact_index]
    log_writers = steps[run_index + 1 : artifact_index]

    # The upload follows the scenarios immediately apart from the steps whose
    # output belongs to the logs: the gate clock's closing stamp ends the
    # interval around the gate, the sampler's stop ends the sampler, and the
    # toolchain record, the operation summary and the profiling summary are all
    # written into the log directory the artifact carries off. Each must run before the upload or its evidence is
    # never retained, so the intervening names are pinned rather than left to
    # drift — a record written after the upload would be silently lost. The
    # order is the load-bearing part: the closing stamp comes first so the
    # interval it reports is the gate's own rather than one that swallowed the
    # reporting work, and the sampler's stop comes before the two records so the
    # logs are packed after the measurements they carry have ended.
    intervening = [step["name"] for step in log_writers]
    assert intervening == [
        "Stop the gate clock",
        "Stop the resource sampler",
        "Record the executed toolchain",
        "Summarise the Podman operations",
        "Summarize Molecule profiling",
    ], (
        "only the gate clock's closing stamp, the sampler's stop and the log "
        f"records may sit between Molecule and the upload; found {intervening}"
    )
    assert all(step.get("if") == "always()" for step in log_writers), (
        "a step between the gate and the upload that only runs on success loses "
        "the evidence of a failed run"
    )
    assert artifact_step["if"] == "always()", (
        "Molecule logs must upload after failed scenario runs"
    )
    assert artifact_step["uses"].startswith("actions/upload-artifact@"), (
        "Molecule logs must use GitHub's artifact action"
    )
    artifact_options = artifact_step["with"]
    assert artifact_options["name"] == MOLECULE_LOG_ARTIFACT_NAME, (
        "the artifact name must identify the workflow run and attempt"
    )
    assert artifact_options["path"] == MOLECULE_LOG_ARTIFACT_PATH, (
        "the artifact must retain the scheduler's run-specific log directory"
    )
    assert artifact_options["if-no-files-found"] == "ignore", (
        "an early infrastructure failure must not turn missing logs into a job failure"
    )
    assert artifact_options["retention-days"] == 7, (
        "diagnostic logs need explicit short retention"
    )


def test_molecule_workflow_summarizes_profiling_before_uploading_logs() -> None:
    """The summary must be published before the logs that carry it are uploaded.

    The step writes the fingerprint into the log directory, so an upload that
    ran first would retain the logs without it -- and the artefact would be
    missing exactly the file a later comparison reads to decide whether the two
    runs are comparable. The step's own contents are held by
    ``tests/test_ci_molecule_profiling_contract.py``.
    """
    workflow = yaml.safe_load(MOLECULE_WORKFLOW.read_text(encoding="utf-8"))
    steps = workflow["jobs"]["rocky10-podman"]["steps"]
    summary_index = next(
        index
        for index, step in enumerate(steps)
        if step["name"] == "Summarize Molecule profiling"
    )
    upload_index = next(
        index
        for index, step in enumerate(steps)
        if step["name"] == "Upload Molecule scenario logs"
    )

    assert summary_index < upload_index, (
        "the fingerprint must be written into the log directory before the "
        "artefact that is meant to carry it is uploaded"
    )


def test_molecule_workflow_installs_from_the_lock() -> None:
    """CI must resolve its toolchain through the lock, not beside it.

    The retired step installed `ansible-core` with `uv tool install` and the
    Galaxy collections beside it, while `make test-podman` resolved its own
    unpinned `--with` set on top. Two resolutions of the same tools means the
    version CI named was not necessarily the version a scenario ran, so the
    assertion is now that the lane reaches the locked Make targets at all — and
    that the unpinned forms are gone rather than merely supplemented.
    """
    workflow = yaml.safe_load(MOLECULE_WORKFLOW.read_text(encoding="utf-8"))
    rocky10_podman_job = workflow["jobs"]["rocky10-podman"]
    setup_step = next(
        step
        for step in rocky10_podman_job["steps"]
        if step["name"] == "Materialize the locked Molecule environment"
    )

    # The interpreter is named through a job variable so the cache keys and the
    # install agree on one value. Resolve the reference rather than matching the
    # token: a variable set to `latest`, or a misspelt name, would pass a
    # token-only match.
    assert rocky10_podman_job["env"]["PYTHON_VERSION"] == MOLECULE_PYTHON_VERSION, (
        "the Molecule job must pin the managed interpreter version"
    )
    assert "UV_PYTHON_PREFERENCE" not in setup_step.get("env", {}), (
        "the managed-interpreter preference belongs in the locked projects' "
        "manifests, not on the step"
    )
    assert setup_step["env"]["MOLECULE_DRIVER"] == "podman", (
        "the setup step must select the driver extra it materializes"
    )
    assert "make molecule-dependencies" in setup_step["run"], (
        "the lane must materialize the locked environment through the Makefile"
    )
    assert "uv tool install" not in setup_step["run"], (
        "a tool install resolves outside the lock this lane now depends on"
    )
    assert "ANSIBLE_CORE_VERSION" not in rocky10_podman_job["env"], (
        "the Core pin lives in tools/molecule/pyproject.toml; a second copy here "
        "is free to drift from the lock the scenarios actually use"
    )
    for step in rocky10_podman_job["steps"]:
        body = step.get("run") or ""
        assert "uv tool install" not in body, (
            f"{step['name']!r} installs a tool outside the committed lock"
        )


def test_molecule_workflow_hashes_every_lock_input_in_its_cache_keys() -> None:
    """Each cache generation is keyed on the files that decide its contents.

    A key that omits a lock lets a stale generation serve a changed resolution:
    the restore reports success, the setup step reuses an archive built for
    other versions, and nothing in the log says so.
    """
    workflow = yaml.safe_load(MOLECULE_WORKFLOW.read_text(encoding="utf-8"))
    steps = {step["name"]: step for step in workflow["jobs"]["rocky10-podman"]["steps"]}
    gate_key = steps["Restore gate uv store"]["with"]["key"]

    for name in EXPECTED_GATE_KEY_HASHES:
        assert f"'{name}'" in gate_key, (
            f"the gate uv store key must hash {name!r}; a generation keyed "
            "without it can serve a resolution the lock no longer describes"
        )
    assert "ANSIBLE_CORE_VERSION" not in gate_key, (
        "the retired Core variable no longer names what this lane resolves"
    )
    tooling_key = steps["Restore Ansible tooling"]["with"]["key"]
    for name in EXPECTED_TOOLING_KEY_HASHES:
        assert f"'{name}'" in tooling_key, f"the Ansible tooling key must hash {name!r}"
