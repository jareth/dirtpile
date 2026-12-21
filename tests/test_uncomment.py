"""uncomment.py: the comments go, and nothing that only looks like one."""
import unittest

import uncomment


class JsTest(unittest.TestCase):
    def check(self, src, want):
        self.assertEqual(uncomment.js(src), want)

    def test_line_comments(self):
        self.check("// head\nconst a = 1;  // why\n\n  // indented\nb();\n",
                   "const a = 1;\n\nb();\n")

    def test_block_comments(self):
        self.check("/* one\n   two */\nx();\ntry { y(); } catch (e) { /* ignore */ }\n",
                   "x();\ntry { y(); } catch (e) { }\n")
        self.check("a/**/b\n", "a b\n")  # words stay apart
        self.check("return /*\n*/ x\n", "return\n x\n")  # a line break inside still breaks the line

    def test_strings_keep_slashes(self):
        for src in ('const u = "https://x.example/a";\n', "const c = '/* no */';\n",
                    'const q = "say \\"//\\" twice";\n'):
            self.check(src, src)

    def test_templates(self):
        src = "html`<a href=\"//x\">${a /* note */ + `in ${ {b: 1}.b } // kept`}</a>` // gone\n"
        self.check(src, "html`<a href=\"//x\">${a + `in ${ {b: 1}.b } // kept`}</a>`\n")

    def test_regex_or_division(self):
        for src in ('s.replace(/[&<>"\']/g, f);\n', "x = /^https?:\\/\\//i.test(v);\n",
                    "const r = /[/]/;\n", "if (!/a/.test(s)) return /b/;\n", "y = a / b / c;\n",
                    "z = f(x) / 2 + arr[0] / 3;\n"):
            self.check(src, src)
        self.check("a = b / c; // half\n", "a = b / c;\n")

    def test_crlf(self):
        self.check("// c\r\nx();\r\n", "x();\r\n")

    def test_unreadable_text_raises(self):
        for src in ('"open', "`open", "/* open", "x = /open\n", "`${a`"):
            with self.subTest(src=src), self.assertRaises(ValueError):
                uncomment.js(src)


class CssHtmlTest(unittest.TestCase):
    def test_css(self):
        src = '/* a\n   b */\nh1 { color: red; }  /* why */\n.x::after { content: "/* not */"; }\n'
        self.assertEqual(uncomment.css(src), 'h1 { color: red; }\n.x::after { content: "/* not */"; }\n')

    def test_html(self):
        src = ("<head>\n<!-- two\n     lines -->\n<meta>\n  <!-- one -->\n"
               "<script src=x></script>  <!-- end -->\n</head>\n")
        self.assertEqual(uncomment.html(src), "<head>\n<meta>\n<script src=x></script>\n</head>\n")


if __name__ == "__main__":
    unittest.main()
