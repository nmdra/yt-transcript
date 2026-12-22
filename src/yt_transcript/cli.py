"""Command-line orchestration. Stdout receives only completed output."""

import argparse
import os
import sys
from collections.abc import Sequence
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any, NoReturn

from . import __version__
from .config import AppConfig, load_config, resolve_config, resolve_thinking
from .errors import AppError, ErrorInfo, render_cli_error, render_diagnostics
from .progress import TerminalProgress


class SafeArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        # Argparse's default message can echo secrets from arbitrary argv values.
        raise _invalid("Invalid command-line arguments. Use --help.")


def _parser() -> argparse.ArgumentParser:
    parser = SafeArgumentParser(description="English YouTube transcript processor")
    parser.add_argument("url", nargs="?")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--mcp", action="store_true")
    parser.add_argument("--doctor", action="store_true")
    parser.add_argument("--preview", action="store_true")
    parser.add_argument("-o", "--output", type=Path)
    parser.add_argument(
        "-c",
        "--copy",
        action="store_true",
        help="Also copy output to the system clipboard",
    )
    parser.add_argument("--no-clobber", action="store_true")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--raw", dest="mode", action="store_const", const="raw")
    modes.add_argument("--raw-vtt", dest="mode", action="store_const", const="raw-vtt")
    parser.add_argument("--provider", choices=("pi", "openrouter", "deepseek"))
    parser.add_argument("--model")
    parser.add_argument("--max-chunks", type=int)
    parser.add_argument("--boundary-context-chars", type=int)
    parser.add_argument(
        "--editorial-mode", choices=("standard", "focused", "summarized")
    )
    parser.add_argument("--language")
    parser.add_argument("--json", action="store_true")
    sponsor = parser.add_mutually_exclusive_group()
    sponsor.add_argument("--sponsorblock", action="store_true", default=None)
    sponsor.add_argument("--no-sponsorblock", dest="sponsorblock", action="store_false")
    cached = parser.add_mutually_exclusive_group()
    cached.add_argument("--cache", dest="cache", action="store_true", default=None)
    cached.add_argument("--no-cache", dest="cache", action="store_false")
    configs = parser.add_mutually_exclusive_group()
    configs.add_argument("--config", type=Path)
    configs.add_argument("--no-config", action="store_true")
    parser.add_argument("-v", "--verbose", action="store_true", default=None)
    return parser


def _invalid(message: str) -> AppError:
    return AppError(ErrorInfo("CONFIG_INVALID", message, phase="config"))


def _emit(data: bytes, *, copy_command: list[str] | None = None) -> None:
    if copy_command is not None:
        from .clipboard import copy_output

        copy_output(data, copy_command)
    # Real stdout uses explicit UTF-8 bytes, independent of terminal locale.
    buffer = getattr(sys.stdout, "buffer", None)
    if buffer is not None:
        buffer.write(data)
        buffer.flush()
    else:
        sys.stdout.write(data.decode("utf-8"))
        sys.stdout.flush()


def _broken_pipe_exit() -> int:
    # Prevent a second failing flush and traceback during interpreter shutdown.
    try:
        descriptor = sys.stdout.fileno()
        null = os.open(os.devnull, os.O_WRONLY)
        try:
            os.dup2(null, descriptor)
        finally:
            os.close(null)
    except AttributeError, OSError, ValueError:
        pass
    return 1


def _json_error(exc: AppError, *, verbose: bool) -> str:
    from .json_output import error_document, serialize

    return serialize(error_document(exc, verbose=verbose))


def _write_error(exc: AppError, *, json_requested: bool, verbose: bool) -> None:
    if json_requested:
        sys.stderr.write(_json_error(exc, verbose=verbose))
        return
    sys.stderr.write(render_cli_error(exc))
    if verbose:
        sys.stderr.write(render_diagnostics(exc))


def _caption_line(language: str, automatic: bool, translated: bool | None) -> str:
    source = "automatic" if automatic else "manual"
    origin = (
        "origin-unknown"
        if translated is None
        else ("translated" if translated else "original")
    )
    return f"caption: {language}; source={source}; {origin}"


def _transcribe(
    args: argparse.Namespace, config: AppConfig, progress: TerminalProgress
) -> None:
    verbose = config.verbose
    language = config.captions.language
    if not args.url:
        raise _invalid("A YouTube video URL is required.")
    from .downloader import download_caption_vtt, validate_youtube_url
    from .formatter import (
        ensure_formatter,
        format_transcript,
        plan_transcript_formatting,
    )
    from .output import validate_output, write_output
    from .service import get_cached_snapshot
    from .transcript_cache import TranscriptCache

    canonical = validate_youtube_url(args.url)
    if args.no_clobber and args.output is None:
        raise _invalid("--no-clobber requires --output.")
    if config.mode != "markdown" and (
        args.provider is not None
        or args.model is not None
        or args.max_chunks is not None
        or args.editorial_mode is not None
    ):
        raise _invalid("Explicit formatter flags require Markdown mode.")
    if args.preview and (
        config.mode != "markdown" or args.output is not None or args.no_clobber
    ):
        raise _invalid("--preview requires Markdown mode and no output path.")
    if args.boundary_context_chars is not None:
        if config.mode != "markdown" or config.editorial_mode == "summarized":
            raise _invalid("Boundary context requires standard/focused Markdown mode.")
        if not 0 <= args.boundary_context_chars <= 1000:
            raise _invalid(
                "Boundary context must be from 0 through 1000 characters per side."
            )
    if args.output:
        validate_output(args.output, no_clobber=args.no_clobber)
    if config.mode == "markdown" and not args.preview:
        ensure_formatter(config.provider, config.model)
    if (
        args.preview
        and config.provider in ("openrouter", "deepseek")
        and not config.model
    ):
        from .errors import classify_deepseek_failure, classify_openrouter_failure

        if config.provider == "deepseek":
            raise classify_deepseek_failure(
                "DEEPSEEK_NOT_CONFIGURED", phase="runtime_check"
            )
        raise classify_openrouter_failure(
            "OPENROUTER_NOT_CONFIGURED", phase="runtime_check"
        )
    if config.mode == "raw-vtt" and args.sponsorblock:
        raise _invalid("--sponsorblock cannot be used with --raw-vtt.")
    if config.mode == "raw-vtt" and args.json:
        raise _invalid("--json cannot be used with --raw-vtt.")
    copy_command = None
    if args.copy:
        from .clipboard import clipboard_command

        copy_command = clipboard_command()
    progress.stage("fetch")
    if config.mode == "raw-vtt":
        raw_download = download_caption_vtt(
            canonical, language=language, verbose=verbose
        )
        data = raw_download.vtt
        if verbose and not args.json:
            progress.write_line(
                _caption_line(
                    raw_download.language,
                    raw_download.automatic,
                    raw_download.translated,
                )
            )
    else:
        cache_policy = config.sponsorblock.resolved()
        downloaded = get_cached_snapshot(
            canonical,
            "filtered" if cache_policy.enabled else "full",
            sponsorblock=config.sponsorblock,
            cache=TranscriptCache(**asdict(config.cache)),
            language=language,
        )
        effective = config.mode == "markdown"
        body = downloaded.effective_body if effective else downloaded.body
        lookup = (
            downloaded.projection.lookup
            if effective and downloaded.projection
            else downloaded.metadata.sponsorblock
        )
        if lookup.warning and not args.json:
            progress.write_line(lookup.warning)
        if verbose and not args.json:
            progress.write_line(
                _caption_line(
                    downloaded.language,
                    downloaded.automatic,
                    downloaded.translated,
                )
            )
            if downloaded.cache_hit:
                progress.write_line("cache: reused local source snapshot")
        if args.preview:
            plan = plan_transcript_formatting(
                body,
                sections=downloaded.effective_sections,
                chunk_chars=config.chunk_chars,
                summary_synthesis_chars=config.summary_synthesis_chars,
                max_chunks=config.max_chunks,
                editorial_mode=config.editorial_mode,
                provider=config.provider,
                boundary_context_chars=args.boundary_context_chars or 0,
            )
            thinking, thinking_level = resolve_thinking(
                config.provider,
                config.editorial_mode,
                config.thinking,
                config.thinking_level,
            )
            thinking_label = (
                "backend default" if thinking is None else "on" if thinking else "off"
            )
            lines = [
                f"canonical URL: {canonical}",
                f"cleaned characters: {len(downloaded.body)}",
                f"retained input characters: {len(body)}",
                f"SponsorBlock status: {lookup.status}",
                f"removed cues: {downloaded.projection.receipt.removed_cue_count if downloaded.projection else 0}",
                f"planned formatter invocations: {plan.call_count}",
                f"largest chunk characters: {max(plan.character_counts, default=0)}",
                f"configured chunk limit: {config.chunk_chars}",
                f"configured summary synthesis limit: {config.summary_synthesis_chars}",
                f"planned synthesis invocations: {1 if plan.synthesis_required else 0}",
                f"summary notes hard output limit: {getattr(plan, 'summary_note_chars', None) or 'not applicable'}",
                f"maximum chunks: {config.max_chunks if config.max_chunks is not None else 'unlimited'}",
                f"cap result: {'within limit' if plan.within_cap else 'exceeds limit'}",
                f"provider: {config.provider}",
                f"model selection: {config.model or 'Pi configured default'}",
                f"editorial mode: {config.editorial_mode}",
                f"requested thinking: {thinking_label}",
                f"requested thinking level: {thinking_level or 'not selected'}",
            ]
            if config.provider == "deepseek" and thinking_level == "medium":
                lines.append("DeepSeek effort mapping: medium -> high")
            if args.boundary_context_chars is not None:
                lines.append(
                    f"boundary context characters per side: {args.boundary_context_chars}"
                )
            progress.close()
            if args.json:
                from .json_output import preview_document, serialize

                _emit(
                    serialize(
                        preview_document(
                            canonical_url=canonical,
                            language=downloaded.language,
                            automatic=downloaded.automatic,
                            translated=downloaded.translated,
                            cache_enabled=config.cache.enabled,
                            cache_hit=downloaded.cache_hit,
                            cleaned_characters=len(downloaded.body),
                            retained_characters=len(body),
                            sponsorblock_enabled=lookup.enabled,
                            sponsorblock_status=lookup.status,
                            removed_cues=(
                                downloaded.projection.receipt.removed_cue_count
                                if downloaded.projection
                                else 0
                            ),
                            warning=lookup.warning,
                            plan_invocations=plan.call_count,
                            character_counts=plan.character_counts,
                            synthesis_invocations=1 if plan.synthesis_required else 0,
                            summary_note_limit=getattr(
                                plan, "summary_note_chars", None
                            ),
                            within_cap=plan.within_cap,
                            configured_chunk_chars=config.chunk_chars,
                            configured_summary_synthesis_chars=(
                                config.summary_synthesis_chars
                            ),
                            max_chunks=config.max_chunks,
                            provider=config.provider,
                            model=config.model,
                            editorial_mode=config.editorial_mode,
                            thinking=thinking,
                            thinking_level=thinking_level,
                            boundary_context_chars=args.boundary_context_chars,
                        )
                    ).encode("utf-8"),
                    copy_command=copy_command,
                )
            else:
                _emit(
                    ("\n".join(lines) + "\n").encode("utf-8"),
                    copy_command=copy_command,
                )
            return
        if config.mode == "markdown":
            progress.stage("format")
            thinking_kwargs: dict[str, Any] = {}
            if config.provider == "deepseek":
                thinking_kwargs["deepseek"] = config.deepseek
            if config.thinking is not None:
                thinking_kwargs["thinking"] = config.thinking
            if config.thinking_level is not None:
                thinking_kwargs["thinking_level"] = config.thinking_level
            body = format_transcript(
                body,
                model=config.model,
                provider=config.provider,
                openrouter=config.openrouter,
                chunk_chars=config.chunk_chars,
                summary_synthesis_chars=config.summary_synthesis_chars,
                timeout_seconds=config.timeout_seconds,
                max_chunks=config.max_chunks,
                sections=downloaded.effective_sections,
                editorial_mode=config.editorial_mode,
                on_progress=progress.chunks if progress.enabled else None,
                boundary_context_chars=args.boundary_context_chars or 0,
                **thinking_kwargs,
            )
        if args.json:
            from .json_output import serialize, transcript_document

            mapping = downloaded.mapping(effective=effective)
            if not args.output:
                mapping = mapping | {"description": None}
            cues = (
                [
                    {
                        "start_seconds": cue.start_ms / 1000,
                        "end_seconds": cue.end_ms / 1000,
                        "text": cue.text,
                    }
                    for cue in downloaded.fragments
                ]
                if config.mode == "raw"
                else None
            )
            data = serialize(
                transcript_document(
                    mode=config.mode,
                    metadata=mapping,
                    body=body,
                    cache_enabled=config.cache.enabled,
                    cache_hit=downloaded.cache_hit,
                    cues=cues,
                )
            ).encode("utf-8")
        else:
            document = (
                downloaded.document(body, effective=effective)
                if args.output
                else body.rstrip() + "\n"
            )
            data = document.encode("utf-8")
    if args.output:
        progress.stage("output")
        if copy_command is not None:
            from .clipboard import copy_output

            copy_output(data, copy_command)
        write_output(args.output, data, no_clobber=args.no_clobber)
    else:
        progress.close()
        _emit(data, copy_command=copy_command)


def main(argv: Sequence[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    json_requested = "--json" in arguments
    parser = _parser()
    try:
        args = parser.parse_args(arguments)
    except SystemExit as exc:
        return int(exc.code or 0)
    except AppError as exc:
        _write_error(exc, json_requested=json_requested, verbose=False)
        return 2
    except KeyboardInterrupt:
        return 130
    except BrokenPipeError:
        return _broken_pipe_exit()
    verbose = bool(args.verbose)
    progress = TerminalProgress(
        sys.stderr, enabled=False if args.mcp or args.doctor or args.json else None
    )
    try:
        restricted = (
            args.copy
            or args.url is not None
            or args.preview
            or args.output is not None
            or args.no_clobber
            or args.mode is not None
            or args.boundary_context_chars is not None
            or args.provider is not None
            or args.model is not None
            or args.max_chunks is not None
            or args.sponsorblock is not None
            or args.editorial_mode is not None
            or args.language is not None
            or args.cache is not None
        )
        if args.doctor:
            if (
                args.copy
                or args.url is not None
                or args.preview
                or args.output is not None
                or args.no_clobber
                or args.mode is not None
                or args.max_chunks is not None
                or args.sponsorblock is not None
                or args.editorial_mode is not None
                or args.mcp
                or args.boundary_context_chars is not None
                or args.language is not None
                or args.cache is not None
            ):
                raise _invalid(
                    "--doctor permits provider, model, config selection, and --verbose."
                )
            from .doctor import render_doctor, run_doctor

            doctor_config = resolve_config(
                load_config(args.config, disabled=args.no_config),
                provider=args.provider,
                model=args.model,
            )
            report = run_doctor(
                include_pi=doctor_config.provider == "pi",
                provider=doctor_config.provider,
                model=doctor_config.model,
                cache=doctor_config.cache,
            )
            if args.json:
                from .json_output import doctor_document, serialize

                _emit(serialize(doctor_document(report)).encode("utf-8"))
            else:
                _emit(render_doctor(report).encode("utf-8"))
            return 0 if report.healthy else 1
        if args.mcp and args.json:
            raise _invalid("--json cannot be used with --mcp.")
        if args.mcp and restricted:
            raise _invalid("--mcp permits only config selection and --verbose.")
        file_config = load_config(args.config, disabled=args.no_config)
        config = (
            replace(
                file_config,
                verbose=args.verbose
                if args.verbose is not None
                else file_config.verbose,
            )
            if args.mcp
            else resolve_config(
                file_config,
                mode=args.mode,
                verbose=args.verbose,
                provider=args.provider,
                model=args.model,
                max_chunks=args.max_chunks,
                sponsorblock=args.sponsorblock,
                editorial_mode=args.editorial_mode,
                language=args.language,
                cache=args.cache,
            )
        )
        verbose = config.verbose
        if args.mcp:
            resolve_thinking(
                config.provider,
                config.editorial_mode,
                config.thinking,
                config.thinking_level,
            )
            try:
                from .mcp_server import run_stdio_server

                run_stdio_server(config)
            except ModuleNotFoundError as exc:
                if exc.name and (exc.name == "mcp" or exc.name.startswith("mcp.")):
                    raise AppError(
                        ErrorInfo(
                            "RUNTIME_MISSING",
                            "The optional MCP extra is required.",
                            "Install this project with the mcp extra.",
                            "runtime_check",
                        )
                    ) from None
                raise
            return 0
        if config.captions.language == "auto":
            raise AppError(
                ErrorInfo(
                    "CONFIG_INVALID",
                    "language = 'auto' is only supported by the MCP server.",
                    "Set a concrete [captions].language for CLI runs, such as 'en'.",
                    "config",
                )
            )
        progress.set_provider(config.provider)
        _transcribe(args, config, progress)
        return 0
    except AppError as exc:
        progress.close()
        _write_error(exc, json_requested=args.json, verbose=verbose)
        return 2 if exc.info.code in ("INVALID_URL", "CONFIG_INVALID") else 1
    except KeyboardInterrupt:
        progress.close()
        _write_error(
            AppError(ErrorInfo("INTERRUPTED", "Operation interrupted.")),
            json_requested=args.json,
            verbose=False,
        )
        return 130
    except BrokenPipeError:
        progress.close()
        return _broken_pipe_exit()
    except OSError:
        progress.close()
        _write_error(
            AppError(ErrorInfo("OUTPUT_FAILED", "Output could not be written.")),
            json_requested=args.json,
            verbose=False,
        )
        return 1
    except Exception:
        progress.close()
        _write_error(
            AppError(ErrorInfo("INTERNAL_ERROR", "Operation failed unexpectedly.")),
            json_requested=args.json,
            verbose=False,
        )
        return 1
    finally:
        progress.close()
