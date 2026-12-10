"""Publish a clean DOCX copy, verifying that tracked changes were accepted."""

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from zipfile import BadZipFile, ZipFile

from lxml import etree
from office.soffice import run_soffice


WORD_NAMESPACES = {
    "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "http://purl.oclc.org/ooxml/wordprocessingml/main",
}
KEEP_CONTENT = {"ins", "moveTo"}
DROP_CONTENT = {"del", "moveFrom", "delText", "delInstrText"}
CURRENT_PROPERTIES = {
    "rPrChange", "pPrChange", "tblPrChange", "tblPrExChange", "tblGridChange",
    "trPrChange", "tcPrChange", "sectPrChange", "numberingChange",
}
STRUCTURAL = {
    "cellDel", "cellIns", "cellMerge", "moveFromRangeStart", "moveFromRangeEnd", "moveToRangeStart",
    "moveToRangeEnd", "customXmlDelRangeStart", "customXmlDelRangeEnd", "customXmlInsRangeStart",
    "customXmlInsRangeEnd", "customXmlMoveFromRangeStart", "customXmlMoveFromRangeEnd",
    "customXmlMoveToRangeStart", "customXmlMoveToRangeEnd",
}
REVISIONS = KEEP_CONTENT | DROP_CONTENT | CURRENT_PROPERTIES | STRUCTURAL

ACCEPT_CHANGES_MACRO = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE script:module PUBLIC "-//OpenOffice.org//DTD OfficeDocument 1.0//EN" "module.dtd">
<script:module xmlns:script="http://openoffice.org/2000/script" script:name="Module1" script:language="StarBasic">
    Sub AcceptAllTrackedChanges()
        Dim document As Object
        Dim dispatcher As Object

        document = ThisComponent.CurrentController.Frame
        dispatcher = createUnoService("com.sun.star.frame.DispatchHelper")
        dispatcher.executeDispatch(document, ".uno:AcceptAllTrackedChanges", "", 0, Array())
        ThisComponent.store()
        ThisComponent.close(True)
        StarDesktop.terminate()
    End Sub
</script:module>"""


def word_name(element):
    if isinstance(element.tag, str) and element.tag.startswith("{"):
        tag = etree.QName(element)
        if tag.namespace in WORD_NAMESPACES:
            return tag.localname
    return ""


def tracked_parts(package):
    if "word/document.xml" not in package.namelist():
        raise ValueError("DOCX package has no Word document")
    for entry in package.infolist():
        if not entry.filename.startswith("word/") or not entry.filename.endswith(".xml"):
            continue
        parser = etree.XMLParser(resolve_entities=False, load_dtd=False, no_network=True)
        root = etree.fromstring(package.read(entry), parser=parser)
        edits = [(node, name) for node in root.iter() if (name := word_name(node)) in REVISIONS]
        if edits:
            yield entry.filename, root, edits


def accept_inline(source, destination):
    """Accept content and properties directly. Writer handles structural revisions."""
    with ZipFile(source) as package:
        changed = {}
        for part, root, edits in tracked_parts(package):
            if any(name in STRUCTURAL or name in (KEEP_CONTENT | DROP_CONTENT)
                   and word_name(node.getparent()) in {"rPr", "trPr", "tcPr"}
                   for node, name in edits):
                return False
            # Work from the leaves so nested insertions and deletions retain
            # their enclosing change's semantics.
            for node, name in reversed(edits):
                parent = node.getparent()
                if name in KEEP_CONTENT:
                    position = parent.index(node)
                    for child in node:
                        parent.insert(position, child)
                        position += 1
                parent.remove(node)
            changed[part] = etree.tostring(root, encoding="UTF-8", xml_declaration=True)
        if not changed:
            shutil.copyfile(source, destination)
            return True
        with ZipFile(destination, "w") as output:
            for entry in package.infolist():
                content = changed.get(entry.filename)
                output.writestr(entry, package.read(entry) if content is None else content)
    return True


def accept_structural(source, destination, profile):
    profile_arg = f"-env:UserInstallation={profile.as_uri()}"
    setup = run_soffice([profile_arg, "--headless", "--terminate_after_init"],
                        capture_output=True, text=True, timeout=10)
    if setup.returncode:
        raise ValueError(f"LibreOffice could not initialize: {setup.stderr.strip()}")
    macro_dir = profile / "user/basic/Standard"
    macro_dir.mkdir(parents=True, exist_ok=True)
    (macro_dir / "Module1.xba").write_text(ACCEPT_CHANGES_MACRO, encoding="utf-8")
    shutil.copyfile(source, destination)
    result = run_soffice(
        [profile_arg, "--headless", "--norestore", str(destination.absolute()),
         "vnd.sun.star.script:Standard.Module1.AcceptAllTrackedChanges?language=Basic&location=application"],
        capture_output=True, text=True, timeout=30,
    )
    if result.returncode:
        raise ValueError(f"LibreOffice failed: {result.stderr.strip()}")


def accept_changes(input_file: str, output_file: str) -> tuple[None, str]:
    source, output = Path(input_file), Path(output_file)
    if source.suffix.lower() != ".docx" or output.suffix.lower() != ".docx":
        return None, "Error: Input and output must be DOCX files"
    if not source.is_file():
        return None, f"Error: Input file not found: {input_file}"
    if output.exists():
        return None, f"Error: Output file already exists: {output_file}"
    try:
        output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=output.parent.resolve()) as temporary:
            work = Path(temporary)
            staged = work / "accepted.docx"
            if not accept_inline(source, staged):
                accept_structural(source, staged, work / "profile")
            with ZipFile(staged) as package:
                if next(tracked_parts(package), None) is not None:
                    raise ValueError("The output still contains tracked changes")
            if os.name == "nt":
                staged.rename(output)
            else:
                os.link(staged, output)
    except subprocess.TimeoutExpired:
        return None, "Error: LibreOffice timed out before accepting tracked changes"
    except (OSError, ValueError, BadZipFile, etree.XMLSyntaxError) as error:
        return None, f"Error: {error}"
    return None, f"Successfully accepted all tracked changes: {input_file} -> {output_file}"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Accept all tracked changes in a DOCX copy")
    parser.add_argument("input_file", help="Input DOCX file with tracked changes")
    parser.add_argument("output_file", help="New output DOCX file")
    args = parser.parse_args()
    _, message = accept_changes(args.input_file, args.output_file)
    print(message)
    raise SystemExit(int(message.startswith("Error:")))
