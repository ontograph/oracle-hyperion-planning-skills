"""R1-19: SKILL.md checks and routing. Run: python3.13 tests/test_skill_md.py"""
import ast
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.normpath(os.path.join(HERE, ".."))
SKILLS_ROOT = os.path.dirname(SKILL_DIR)
SKILL_MD = os.path.join(SKILL_DIR, "SKILL.md")
KNOWLEDGE_PY = os.path.join(SKILL_DIR, "scripts", "knowledge.py")
THIS_FILE = os.path.abspath(__file__)
ROUTED = ("hyperion-mdx-query", "hyperion-form-data")
SKIP_DIRS = ("__pycache__", "wheels")
PASSWORD_LITERAL = re.compile(r"password=(?![\s<{$*\"'>]|$)", re.IGNORECASE)
HEX_TOKEN = re.compile(r"[0-9a-fA-F]{41,}")


def read_text(path):
    """Return the file text (UTF-8)."""
    with open(path, encoding="utf-8") as f:
        return f.read()


def frontmatter_lines(path):
    """Return the lines between the two '---' fences at the top of a SKILL.md."""
    lines = read_text(path).splitlines()
    if not lines or lines[0].strip() != "---":
        return []
    end = lines.index("---", 1) if "---" in lines[1:] else len(lines)
    return lines[1:end]


def description_of(path):
    """Return the (single) description line of a SKILL.md, or None when missing."""
    found = [ln for ln in frontmatter_lines(path) if ln.startswith("description:")]
    return found[0] if len(found) == 1 else None


def sibling_skill_files():
    """Every SKILL.md of the skills folder, this skill included."""
    out = []
    for name in sorted(os.listdir(SKILLS_ROOT)):
        path = os.path.join(SKILLS_ROOT, name, "SKILL.md")
        if os.path.isfile(path):
            out.append(path)
    return out


def verbs_in_script():
    """Read the VERBS tuple from knowledge.py by parsing its source (the script is not run)."""
    tree = ast.parse(read_text(KNOWLEDGE_PY), filename=KNOWLEDGE_PY)
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "VERBS" for t in node.targets):
            return set(ast.literal_eval(node.value))
    raise AssertionError("VERBS tuple not found in knowledge.py")


def verbs_in_table(text):
    """Return the verb named first in backticks in the Command column of each table row."""
    verbs = set()
    for line in text.splitlines():
        if not line.startswith("|") or "`" not in line:
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        match = re.match(r"`([a-z]+)", cells[1]) if len(cells) > 1 else None
        if match:
            verbs.add(match.group(1))
    return verbs


def headings_of(text):
    """Return the text of every Markdown heading."""
    return [m.group(1).strip() for m in re.finditer(r"^#+\s*(.*)$", text, re.MULTILINE)]


def text_files_under(root):
    """Yield (path, text) for every UTF-8 text file below root, skipping caches and wheels."""
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            path = os.path.join(dirpath, name)
            if os.path.abspath(path) == THIS_FILE:
                continue
            try:
                yield path, read_text(path)
            except (UnicodeDecodeError, OSError):
                continue


class SkillMdTests(unittest.TestCase):
    """Checks on hyperion-knowledge/SKILL.md and on the routing sentence of the other skills."""

    @classmethod
    def setUpClass(cls):
        cls.text = read_text(SKILL_MD)

    def test_length_limits(self):
        """SKILL.md stays within 120 lines and 1500 words."""
        self.assertLessEqual(len(self.text.splitlines()), 120)
        self.assertLessEqual(len(self.text.split()), 1500)

    def test_frontmatter_keys(self):
        """The frontmatter has name, description and allowed-tools."""
        keys = {ln.split(":", 1)[0] for ln in frontmatter_lines(SKILL_MD) if ":" in ln and not ln.startswith(" ")}
        for key in ("name", "description", "allowed-tools"):
            self.assertIn(key, keys)

    def test_table_verbs_are_accepted_by_script(self):
        """Each verb in the SKILL.md table is a verb knowledge.py accepts."""
        table = verbs_in_table(self.text)
        self.assertEqual(table, {"value", "explain", "find", "trace", "status", "build"})
        self.assertFalse(table - verbs_in_script())

    def test_required_sections(self):
        """SKILL.md has the 'Running the script' and 'If Python fails' sections."""
        heads = headings_of(self.text)
        for phrase in ("Running the script", "If Python fails"):
            self.assertTrue(any(phrase in h for h in heads), phrase)

    def test_example_points_to_script(self):
        """The example command path ends in hyperion-knowledge/scripts/knowledge.py."""
        line = next(ln for ln in self.text.splitlines() if "Example:" in ln)
        # quoted ("C:/Users/NAME/...") or unquoted (~/.claude/...: a quoted ~ would not expand in the shell)
        match = re.search(r'"([^"]*knowledge\.py)"', line) or re.search(r'(?<![\w"])(~?/\S*knowledge\.py)\b', line)
        self.assertIsNotNone(match)
        path = match.group(1).replace("\\", "/")
        self.assertTrue(path.endswith("/hyperion-knowledge/scripts/knowledge.py"), path)

    def test_descriptions_are_single_line(self):
        """Every skill description is one line and a quote-safe plain YAML scalar."""
        for path in sibling_skill_files():
            with self.subTest(skill=os.path.basename(os.path.dirname(path))):
                desc = description_of(path)
                self.assertIsNotNone(desc, "description missing or repeated")
                value = desc[len("description:"):].strip()
                self.assertTrue(value and value[0] not in "|>", "multi-line description")
                self.assertNotIn(": ", value)
                self.assertNotIn(" #", value)

    def test_siblings_do_not_mention_knowledge_until_installed(self):
        """The mdx-query and form-data descriptions must NOT mention hyperion-knowledge yet.

        Those sibling skills are live and used now; the routing line ("use hyperion-knowledge first.") was reverted on purpose
        because hyperion-knowledge is not installed. Add the line back (and flip this test) in the install step."""
        for name in ROUTED:
            with self.subTest(skill=name):
                with open(os.path.join(SKILLS_ROOT, name, "SKILL.md"), encoding="utf-8") as f:
                    text = f.read()
                self.assertNotIn("hyperion-knowledge", text)

    def test_no_password_literal_in_skill_folder(self):
        """No file under the skill has password= followed by a literal value."""
        for path, text in text_files_under(SKILL_DIR):
            with self.subTest(file=os.path.relpath(path, SKILL_DIR)):
                self.assertIsNone(PASSWORD_LITERAL.search(text))

    def test_no_long_hex_token_in_skill_md(self):
        """SKILL.md has no hex token longer than 40 characters."""
        self.assertIsNone(HEX_TOKEN.search(self.text))


if __name__ == "__main__":
    unittest.main()
