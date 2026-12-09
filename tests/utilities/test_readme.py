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
