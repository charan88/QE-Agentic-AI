from io import BytesIO
import csv
import io
import json

from docx import Document
from pypdf import PdfReader


# =========================================================
# EXTRACT TEXT FROM ONE FILE
# =========================================================

def extract_text(uploaded_file):

    file_name = uploaded_file.name.lower()
    file_bytes = uploaded_file.getvalue()


    # -----------------------------------------------------
    # TXT / MD
    # -----------------------------------------------------

    if file_name.endswith(
        (
            ".txt",
            ".md",
        )
    ):

        return file_bytes.decode(
            "utf-8",
            errors="ignore",
        )


    # -----------------------------------------------------
    # PDF
    # -----------------------------------------------------

    if file_name.endswith(".pdf"):

        reader = PdfReader(
            BytesIO(file_bytes)
        )

        pages = []

        for page_number, page in enumerate(
            reader.pages,
            start=1,
        ):

            text = (
                page.extract_text()
                or ""
            )

            if text.strip():

                pages.append(
                    f"\n--- Page {page_number} ---\n"
                    f"{text}"
                )

        return "\n".join(
            pages
        )


    # -----------------------------------------------------
    # DOCX
    # -----------------------------------------------------

    if file_name.endswith(".docx"):

        document = Document(
            BytesIO(file_bytes)
        )

        sections = []


        # Paragraphs

        for paragraph in document.paragraphs:

            text = paragraph.text.strip()

            if text:

                sections.append(
                    text
                )


        # Tables

        for table in document.tables:

            for row in table.rows:

                values = [
                    cell.text.strip()
                    for cell in row.cells
                ]

                sections.append(
                    " | ".join(values)
                )


        return "\n".join(
            sections
        )


    # -----------------------------------------------------
    # JSON
    # -----------------------------------------------------

    if file_name.endswith(".json"):

        text = file_bytes.decode(
            "utf-8",
            errors="ignore",
        )

        try:

            data = json.loads(
                text
            )

            return json.dumps(
                data,
                indent=2,
                ensure_ascii=False,
            )

        except json.JSONDecodeError:

            return text


    # -----------------------------------------------------
    # YAML
    # -----------------------------------------------------

    if file_name.endswith(
        (
            ".yaml",
            ".yml",
        )
    ):

        return file_bytes.decode(
            "utf-8",
            errors="ignore",
        )


    # -----------------------------------------------------
    # CSV
    # -----------------------------------------------------

    if file_name.endswith(".csv"):

        text = file_bytes.decode(
            "utf-8",
            errors="ignore",
        )

        reader = csv.reader(
            io.StringIO(text)
        )

        rows = []

        for row in reader:

            rows.append(
                " | ".join(row)
            )

        return "\n".join(
            rows
        )


    # -----------------------------------------------------
    # UNSUPPORTED
    # -----------------------------------------------------

    raise ValueError(
        f"Unsupported file type: "
        f"{uploaded_file.name}"
    )


# =========================================================
# EXTRACT MULTIPLE FILES
# =========================================================

def extract_multiple_files(
    uploaded_files,
):

    documents = []


    if not uploaded_files:

        return documents


    for uploaded_file in uploaded_files:

        try:

            text = extract_text(
                uploaded_file
            )


            if text.strip():

                documents.append(
                    {
                        "source": (
                            uploaded_file.name
                        ),
                        "text": text,
                    }
                )


        except Exception as error:

            documents.append(
                {
                    "source": (
                        uploaded_file.name
                    ),
                    "text": "",
                    "error": str(error),
                }
            )


    return documents