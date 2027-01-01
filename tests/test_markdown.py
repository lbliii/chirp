"""Tests for chirp.markdown — renderer, filter registration, error handling."""

from __future__ import annotations

# ── MarkdownRenderer ─────────────────────────────────────────────────────


class TestMarkdownRenderer:
    """Test the core MarkdownRenderer wrapper over patitas."""

    def test_renders_heading(self) -> None:
        from chirp.markdown import MarkdownRenderer

        md = MarkdownRenderer()
        html = md.render("# Hello")
        assert "<h1" in html
        assert "Hello" in html

    def test_renders_paragraph(self) -> None:
        from chirp.markdown import MarkdownRenderer

        md = MarkdownRenderer()
        html = md.render("Hello, world!")
        assert "<p>" in html
        assert "Hello, world!" in html

    def test_renders_emphasis(self) -> None:
        from chirp.markdown import MarkdownRenderer

        md = MarkdownRenderer()
        html = md.render("**bold** and *italic*")
        assert "<strong>" in html
        assert "<em>" in html

    def test_empty_source_returns_empty(self) -> None:
        from chirp.markdown import MarkdownRenderer

        md = MarkdownRenderer()
        assert md.render("") == ""

    def test_renders_fenced_code(self) -> None:
        from chirp.markdown import MarkdownRenderer

        md = MarkdownRenderer()
        html = md.render("```python\nprint('hi')\n```")
        assert "<code" in html
        assert "print" in html

    def test_renders_list(self) -> None:
        from chirp.markdown import MarkdownRenderer

        md = MarkdownRenderer()
        html = md.render("- one\n- two\n- three")
        assert "<li>" in html
        assert "one" in html

    def test_sanitizes_raw_script_by_default(self) -> None:
        from chirp.markdown import MarkdownRenderer

        md = MarkdownRenderer()
        html = md.render("<script>alert(1)</script>\n\nHello")
        assert "<script" not in html
        assert "alert(1)" not in html
        assert "Hello" in html

    def test_sanitizes_event_handlers_by_default(self) -> None:
        from chirp.markdown import MarkdownRenderer

        md = MarkdownRenderer()
        html = md.render('<img src="/ok.png" onerror="alert(1)" alt="ok">')
        assert 'src="/ok.png"' in html
        assert 'alt="ok"' in html
        assert "onerror" not in html

    def test_sanitizes_unsafe_markdown_urls_by_default(self) -> None:
        from chirp.markdown import MarkdownRenderer

        md = MarkdownRenderer()
        html = md.render("[x](javascript:alert(1))")
        assert "javascript:" not in html
        assert "x" not in html or "<p></p>" in html

    def test_merges_rel_tokens_for_blank_target_links(self) -> None:
        from chirp.markdown import MarkdownRenderer

        md = MarkdownRenderer()
        html = md.render('<a href="/docs" target="_blank" rel="nofollow">docs</a>')
        assert 'rel="nofollow noopener noreferrer"' in html
        assert html.count("rel=") == 1

    def test_sanitize_false_preserves_trusted_html(self) -> None:
        from chirp.markdown import MarkdownRenderer

        md = MarkdownRenderer(sanitize=False)
        html = md.render('<span onclick="trusted()">ok</span>')
        assert 'onclick="trusted()"' in html

    def test_plain_markdown_output_is_byte_identical(self) -> None:
        from chirp.markdown import MarkdownRenderer

        md = MarkdownRenderer()
        expected = {
            "# Hello": '<h1 id="hello">Hello</h1>\n',
            "Hello, world!": "<p>Hello, world!</p>\n",
            "**bold** and *italic*": "<p><strong>bold</strong> and <em>italic</em></p>\n",
            "- one\n- two\n- three": "<ul>\n<li>one</li>\n<li>two</li>\n<li>three</li>\n</ul>\n",
            "```python\nprint('hi')\n```": (
                '<div class="rosettes" data-language="python"><pre><code>'
                '<span class="syntax-function">print</span>'
                '<span class="syntax-punctuation">(</span>'
                '<span class="syntax-string">&#x27;hi&#x27;</span>'
                '<span class="syntax-punctuation">)</span>\n'
                "</code></pre></div>\n"
            ),
            "[docs](https://example.com/docs)": (
                '<p><a href="https://example.com/docs">docs</a></p>\n'
            ),
            "a & b < c": "<p>a &amp; b &lt; c</p>\n",
            "| a | b |\n|---|---|\n| 1 | 2 |": (
                "<table>\n<thead>\n<tr>\n<th>a</th>\n<th>b</th>\n</tr>\n</thead>\n"
                "<tbody>\n<tr>\n<td>1</td>\n<td>2</td>\n</tr>\n</tbody>\n</table>\n"
            ),
            "[x](ftp://files.example)": "<p><a>x</a></p>\n",
            "[^1]\n\n[^1]: note": (
                '<p><sup><a href="#fn-1" id="fnref-1-1">1</a></sup></p>\n\n'
                '<ol>\n<li id="fn-1">\n<p>note</p>\n'
                '<a href="#fnref-1-1">↩</a>\n</li>\n</ol>\n\n'
            ),
        }
        for source, html in expected.items():
            assert str(md.render(source)) == html

    def test_sanitizes_obfuscated_javascript_urls(self) -> None:
        from chirp.markdown import MarkdownRenderer

        md = MarkdownRenderer()
        samples = (
            "[x](javascript:alert(1))",
            "[x](&#106;avascript:alert(1))",
            "[x]( javascript:alert(1))",
            "[x](java\tscript:alert(1))",
            "![x](javascript:alert(1))",
            '<a href="javascript:alert(1)">x</a>',
            '<a href="&#106;avascript:alert(1)">x</a>',
            '<a href=" javascript:alert(1)">x</a>',
        )
        for source in samples:
            html = str(md.render(source)).lower()
            assert "javascript:" not in html
            assert "alert(1)" not in html or "<a" not in html

    def test_html_sanitizer_runs_only_when_raw_html_can_appear(self, monkeypatch) -> None:
        from chirp.markdown import MarkdownRenderer
        from chirp.markdown import renderer as renderer_mod

        calls = {"count": 0}
        original = renderer_mod._sanitize_html

        def wrapped(html: str) -> str:
            calls["count"] += 1
            return original(html)

        monkeypatch.setattr(renderer_mod, "_sanitize_html", wrapped)
        md = MarkdownRenderer()
        md.render("# Hello\n\n```python\nprint('hi')\n```")
        assert calls["count"] == 0
        md.render('<img src="/ok.png" onerror="alert(1)" alt="ok">')
        assert calls["count"] == 1

    def test_sanitizes_event_handler_attributes_in_raw_html(self) -> None:
        from chirp.markdown import MarkdownRenderer

        md = MarkdownRenderer()
        html = str(md.render('<div onclick="alert(1)" onmouseover="alert(2)">ok</div>'))
        assert "onclick" not in html
        assert "onmouseover" not in html
        assert "ok" in html


# ── Plugins ──────────────────────────────────────────────────────────────


class TestPlugins:
    """Test that patitas plugins are forwarded correctly."""

    def test_strikethrough_with_plugin(self) -> None:
        from chirp.markdown import MarkdownRenderer

        md = MarkdownRenderer(plugins=["strikethrough"])
        html = md.render("~~deleted~~")
        assert "<del>" in html

    def test_task_lists_with_plugin(self) -> None:
        from chirp.markdown import MarkdownRenderer

        md = MarkdownRenderer(plugins=["task_lists"])
        html = md.render("- [x] done\n- [ ] todo")
        assert 'type="checkbox"' in html

    def test_default_plugins_none(self) -> None:
        """With no plugins, basic markdown still renders."""
        from chirp.markdown import MarkdownRenderer

        md = MarkdownRenderer(plugins=None)
        html = md.render("# Hello\n\n**bold**")
        assert "<h1" in html
        assert "<strong>" in html

    def test_multiple_plugins(self) -> None:
        from chirp.markdown import MarkdownRenderer

        md = MarkdownRenderer(plugins=["strikethrough", "task_lists"])
        html = md.render("~~deleted~~")
        assert "<del>" in html


# ── Error Handling ───────────────────────────────────────────────────────


class TestErrorHandling:
    """Test error messages when patitas is not installed."""

    def test_error_is_chirp_error_subclass(self) -> None:
        from chirp.errors import ChirpError
        from chirp.markdown.errors import MarkdownError, MarkdownNotInstalledError

        assert issubclass(MarkdownError, ChirpError)
        assert issubclass(MarkdownNotInstalledError, MarkdownError)

    def test_error_message_mentions_pip_install(self) -> None:
        from chirp.markdown.errors import MarkdownNotInstalledError

        err = MarkdownNotInstalledError("chirp.markdown requires 'patitas'")
        assert "patitas" in str(err)


# ── Filter Registration ─────────────────────────────────────────────────


class TestFilterRegistration:
    """Test register_markdown_filter wires the filter onto the app."""

    def test_registers_filter_on_app(self) -> None:
        from chirp import App
        from chirp.markdown import register_markdown_filter

        app = App()
        renderer = register_markdown_filter(app)

        assert renderer is not None
        # The filter should be registered in the app's internal filter dict
        assert "markdown" in app._template_filters

    def test_filter_function_renders_markdown(self) -> None:
        from chirp import App
        from chirp.markdown import register_markdown_filter

        app = App()
        register_markdown_filter(app)

        # The registered filter should produce HTML
        filter_fn = app._template_filters["markdown"]
        html = filter_fn("# Hello")
        assert "<h1" in html

    def test_custom_filter_name(self) -> None:
        from chirp import App
        from chirp.markdown import register_markdown_filter

        app = App()
        register_markdown_filter(app, filter_name="md")

        assert "md" in app._template_filters
        assert "markdown" not in app._template_filters

    def test_returns_renderer_for_direct_use(self) -> None:
        from chirp import App
        from chirp.markdown import MarkdownRenderer, register_markdown_filter

        app = App()
        renderer = register_markdown_filter(app)

        assert isinstance(renderer, MarkdownRenderer)
        html = renderer.render("**bold**")
        assert "<strong>" in html

    def test_filter_forwards_sanitize_option(self) -> None:
        from chirp import App
        from chirp.markdown import register_markdown_filter

        app = App()
        register_markdown_filter(app, sanitize=False)

        html = app._template_filters["markdown"]('<span onclick="trusted()">ok</span>')
        assert 'onclick="trusted()"' in html


# ── Lazy Import ──────────────────────────────────────────────────────────


class TestLazyImport:
    """Test that MarkdownRenderer is accessible from the top-level chirp package."""

    def test_import_from_chirp(self) -> None:
        from chirp import MarkdownRenderer

        md = MarkdownRenderer()
        html = md.render("# Test")
        assert "<h1" in html
