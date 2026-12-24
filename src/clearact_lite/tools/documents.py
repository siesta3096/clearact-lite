import asyncio
import json
import os
from pathlib import Path

from clearact_lite.core.contracts import ToolResult, ToolSpec
from clearact_lite.core.ports import ToolContext
from clearact_lite.storage.inputs import read_path
from clearact_lite.tools.files import object_schema
from clearact_lite.tools.reading import read_page


def extract_document(path: Path, page: int | None, sheet: str | None) -> str:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(path)
        pages = [page - 1] if page is not None else range(len(reader.pages))
        return "\n\n".join(f"[Page {index + 1}]\n{reader.pages[index].extract_text() or ''}" for index in pages)
    if suffix == ".docx":
        from docx import Document

        document = Document(path)
        parts = [p.text for p in document.paragraphs]
        parts += ["\n".join("\t".join(c.text for c in row.cells) for row in table.rows) for table in document.tables]
        return "\n".join(parts)
    if suffix in {".xlsx", ".xlsm"}:
        from openpyxl import load_workbook

        book = load_workbook(path, read_only=True, data_only=False)
        try:
            names = [sheet] if sheet else book.sheetnames
            return "\n\n".join(
                f"[Sheet {name}]\n"
                + "\n".join(
                    "\t".join("" if value is None else str(value) for value in row)
                    for row in book[name].iter_rows(values_only=True)
                )
                for name in names
            )
        finally:
            book.close()
    raise ValueError("document_read supports PDF, DOCX, XLSX/XLSM. Use file_read for text/CSV/JSON.")


class ReadDocument:
    spec = ToolSpec(
        "document_read",
        "Read PDF/DOCX/XLSX in the workspace or an exact absolute file path supplied by the user this turn. "
        "For more characters use next_offset until eof. "
        "PDF page is 1-based; spreadsheets accept an optional sheet name. Scanned PDFs need OCR.",
        object_schema(
            {
                "path": {"type": "string"},
                "offset": {"type": "integer", "minimum": 0},
                "limit": {"type": "integer", "minimum": 1, "maximum": 12000},
                "page": {"type": "integer", "minimum": 1},
                "sheet": {"type": "string"},
            },
            ["path"],
        ),
    )

    async def execute(self, arguments: dict, context: ToolContext) -> ToolResult:
        path = read_path(context.workspace, arguments["path"], context.input_files)
        page = arguments.get("page") if path.suffix.lower() == ".pdf" else None
        sheet = arguments.get("sheet") if path.suffix.lower() in {".xlsx", ".xlsm"} else None
        text = await asyncio.to_thread(extract_document, path, page, sheet)
        source = json.dumps([os.path.normcase(path), page, sheet], ensure_ascii=False)
        return read_page(text, arguments, source, context.tool_result_chars, document=True)
