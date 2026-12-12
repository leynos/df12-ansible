"""Step-summary publication shared by the CI helper scripts.

``ci_image_store.py`` and ``ci_resource_sampler.py`` both print their figure
and then append it to the run's summary page. The destination rule, the parent
directory creation and the fenced block are identical in both; only the heading
and the report differ, so the sequence lives here rather than being written out
once per script.

The Molecule profiling commands publish Markdown they have already rendered,
so :func:`append_markdown_summary` appends it verbatim under the same
destination rule. Those commands run after a gate whose exit status they must
never replace, so that function returns a publication failure for the caller
to print rather than raising it.

A publication failure is otherwise reported as :class:`ReportPublicationError`
rather than as the caller's own domain error. The measurement succeeded and has
already been printed, so what failed is publishing it -- a different thing for
a reader of the lane to be told. Each caller adds this exception to the tuple
its own dispatcher reports.
"""

from __future__ import annotations

import typing as typ
from pathlib import Path

from ci_environment import environment_default

__all__ = [
    "ReportPublicationError",
    "append_markdown_summary",
    "append_step_summary",
    "publish_report",
]

# The runner publishes its per-step summary file through this variable.
STEP_SUMMARY_ENV: typ.Final = "GITHUB_STEP_SUMMARY"


class ReportPublicationError(RuntimeError):
    """The report was taken but could not be written where it was asked for.

    Distinct from a measurement failure on purpose. The figure exists and has
    already been printed; what failed is publishing it to the run's summary,
    which is a different thing for a reader of the lane to be told.
    """


def append_step_summary(
    destination: str | None,
    report: str,
    *,
    heading: str,
) -> None:
    r"""Append the report to a summary file when one is available.

    The named destination wins; otherwise the runner's own step summary is
    used when it is set, so a workflow step needs no wiring for the figure to
    reach the run's summary page. An invocation with neither is not a failure:
    the report has already been printed to standard output, so the summary is
    an addition to the record rather than the record itself.

    Parameters
    ----------
    destination
        Explicit path from the invocation, or ``None`` to consult the
        environment.
    report
        The rendered figure, written verbatim inside a fenced text block.
    heading
        Markdown heading naming what the figure measures, so two lanes on one
        run page do not read as a single report.

    Raises
    ------
    ReportPublicationError
        When the destination cannot be created or written.

    Examples
    --------
    >>> import tempfile, pathlib
    >>> with tempfile.TemporaryDirectory() as directory:
    ...     target = pathlib.Path(directory) / "summary.md"
    ...     append_step_summary(str(target), "pulls=3", heading="Example")
    ...     target.read_text(encoding="utf-8")
    '### Example\n\n```text\npulls=3\n```\n'
    """
    path = _summary_path(destination)
    if path is None:
        return
    try:
        _append_text(path, f"### {heading}\n\n```text\n{report}\n```\n")
    except OSError as error:
        raise ReportPublicationError(_publication_failure(path, error)) from error


def append_markdown_summary(destination: str | None, markdown: str) -> str | None:
    r"""Append rendered Markdown to a summary file, returning any failure.

    The same destination rule as :func:`append_step_summary` applies, but the
    text is appended verbatim: the caller has already rendered its own headings
    and tables. A publication failure is returned instead of raised, because the
    Molecule profiling commands that call this run after the gate and must not
    let a summary they could not write become the step's exit status.

    Parameters
    ----------
    destination
        Explicit path from the invocation, or ``None`` to consult the
        environment.
    markdown
        The rendered Markdown, appended as written.

    Returns
    -------
    str | None
        ``None`` when the text was appended or no destination was available,
        or a bounded description of why it could not be written.

    Examples
    --------
    >>> import tempfile, pathlib
    >>> with tempfile.TemporaryDirectory() as directory:
    ...     target = pathlib.Path(directory) / "summary.md"
    ...     _ = target.write_text("### Earlier step\n\n", encoding="utf-8")
    ...     print(append_markdown_summary(str(target), "### Timings\n"))
    ...     target.read_text(encoding="utf-8")
    None
    '### Earlier step\n\n### Timings\n'
    """
    path = _summary_path(destination)
    if path is None:
        return None
    try:
        _append_text(path, markdown)
    except OSError as error:
        return _publication_failure(path, error)
    return None


def _summary_path(destination: str | None) -> Path | None:
    """Return the summary file to append to, or ``None`` when there is none.

    Returns
    -------
    Path | None
        The named destination, else the runner's step summary when it is set.
    """
    resolved = destination or environment_default(STEP_SUMMARY_ENV)
    return Path(resolved) if resolved else None


def _append_text(path: Path, text: str) -> None:
    """Append *text* to *path*, creating its parent directory.

    The caller decides what a failure means, so the ``OSError`` propagates:
    one public function raises it as a publication error, the other returns
    it.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(text)


def _publication_failure(path: Path, error: OSError) -> str:
    """Describe why the report could not be written to *path*.

    Returns
    -------
    str
        A bounded message naming the destination and the error.
    """
    return f"could not write the report to {path}: {error}"


def publish_report(report: str, *, destination: str | None, heading: str) -> int:
    """Print the report, add it to the run summary, and return exit status 0.

    A helper script's successful run ends the same way every time: the figure
    goes to standard output for the workflow log, and again to the summary page
    under a heading naming the lane. The two destinations are not a choice, so
    there is no branch and no flag -- every caller wants both, and the second
    one is skipped only by ``append_step_summary`` when the runner published
    no summary file.

    Parameters
    ----------
    report
        The rendered figure, printed verbatim.
    destination
        Explicit summary path from the invocation, or ``None`` to consult the
        environment.
    heading
        Markdown heading naming what the figure measures.

    Returns
    -------
    int
        Always 0; the handler's exit status for a run with nothing to report.

    Raises
    ------
    ReportPublicationError
        When the summary destination cannot be created or written.

    Examples
    --------
    >>> import tempfile, pathlib
    >>> with tempfile.TemporaryDirectory() as directory:
    ...     target = pathlib.Path(directory) / "summary.md"
    ...     publish_report("pulls=3", destination=str(target), heading="Example")
    ...     target.read_text(encoding="utf-8").splitlines()[0]
    pulls=3
    0
    '### Example'
    """  # ruff: ignore[docstring-extraneous-exception] - raised by append_step_summary on this module's behalf.
    print(report)
    append_step_summary(destination, report, heading=heading)
    return 0
