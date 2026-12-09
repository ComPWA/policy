from textwrap import dedent

from compwa_policy.utilities.readme import ModifiableReadme


def test_group_header_badges(tmp_path):
    path = tmp_path / "README.md"
    content = dedent("""\
        # Title

        [![First](a.svg)](a)


        [![Second](b.svg)](b)

        Some text.

        [![Example](a.svg)](a)

        [![Example](b.svg)](b)
        """)
    path.write_text(content)
    readme = ModifiableReadme.load(path)
    readme.group_header_badges()
    readme.dump()
    assert path.read_text() == content.replace("](a)\n\n\n", "](a)\n", 1)
    readme = ModifiableReadme.load(path)
    readme.group_header_badges()
    assert not readme.changed


def test_group_header_badges_other_formats(tmp_path):
    path = tmp_path / "README.md"
    content = dedent("""\
        # Title

        ![Plain](a.svg)

        [![Linked](b.svg)](b)<br>

        <a href="c"><img src="c.svg"></a>

        Some text.
        """)
    path.write_text(content)
    readme = ModifiableReadme.load(path)
    readme.group_header_badges()
    readme.dump()
    assert path.read_text() == dedent("""\
        # Title

        ![Plain](a.svg)
        [![Linked](b.svg)](b)<br>
        <a href="c"><img src="c.svg"></a>

        Some text.
        """)


def test_add_badge_to_header_group(tmp_path):
    path = tmp_path / "README.md"
    path.write_text("# Title\n\n[![First](a.svg)](a)\n\nSome text.\n")
    readme = ModifiableReadme.load(path)
    readme.add_badge("[![Second](b.svg)](b)")
    readme.group_header_badges()
    readme.dump()
    expected = "# Title\n\n[![First](a.svg)](a)\n[![Second](b.svg)](b)\n\nSome text.\n"
    assert path.read_text() == expected


def test_add_badge_without_badges(tmp_path):
    path = tmp_path / "README.md"
    path.write_text("# Title\n\nSome text.\n")
    readme = ModifiableReadme.load(path)
    readme.add_badge("[![First](a.svg)](a)")
    readme.dump()
    assert path.read_text() == "# Title\n\n[![First](a.svg)](a)\n\nSome text.\n"
