import io
import json
import re
import zipfile
from html import unescape
from html.parser import HTMLParser

# HTML 静态解析上限（docs/plans/31 P0-4/§6）：防极端嵌套/超大页面放大内存与 LLM 输入。
_HTML_MAX_NODES = 200_000
_HTML_MAX_VISIBLE_CHARS = 1_000_000

# 支持的声明编码白名单（docs/plans/31 P0-3 拍板：UTF-8/GBK/GB2312/GB18030）。
_HTML_CHARSET_WHITELIST = {
    "utf-8": "utf-8",
    "utf8": "utf-8",
    "gbk": "gbk",
    "cp936": "gbk",
    "gb2312": "gb2312",
    "gb18030": "gb18030",
}

_HTML_META_CHARSET_RE = re.compile(rb"<meta[^>]+charset\s*=\s*[\"']?\s*([a-zA-Z0-9_-]+)", re.IGNORECASE)
_HTML_META_HTTP_EQUIV_RE = re.compile(
    rb"<meta[^>]+content\s*=\s*[\"'][^\"']*charset\s*=\s*([a-zA-Z0-9_-]+)", re.IGNORECASE
)

_HTML_INLINE_TAGS = {"span", "em", "i", "b", "strong", "u", "small", "sub", "sup", "code", "abbr", "mark"}
_HTML_BLOCK_BREAK_TAGS = {
    "p", "div", "section", "article", "header", "footer", "nav", "main", "aside",
    "li", "dt", "dd", "td", "th", "tr", "h1", "h2", "h3", "h4", "h5", "h6",
    "ul", "ol", "table", "caption", "blockquote", "pre", "br", "hr",
}
_HTML_SKIP_TAGS = {"script", "style", "template", "noscript", "iframe", "svg", "canvas", "object", "embed"}
_HTML_URL_ATTRS = {
    "a": {"href"},
    "img": {"src"},
    "script": {"src"},
    "link": {"href"},
    "iframe": {"src"},
    "form": {"action"},
    "source": {"src"},
    "video": {"src", "poster"},
    "audio": {"src"},
    "embed": {"src"},
    "object": {"data"},
}
_HTML_TEXT_ATTRS = ("placeholder", "aria-label", "alt", "title")
_HTML_CONSTRAINT_ATTRS = ("required", "minlength", "maxlength", "pattern", "min", "max", "step", "type")


def _html_decode(data) -> tuple[str, str | None]:
    """HTML 字符集解码链（docs/plans/31 P0-3）：
    bytes → BOM(utf-8-sig) → 白名单内声明 charset → 严格 UTF-8 → 严格 GBK/GB18030；
    str → 视为已解码源码（重解析路径），禁止再编码；全部失败 → 明确错误，不静默乱码。"""
    if isinstance(data, str):
        return data, None
    raw = bytes(data)
    declared = None
    head = raw[:65536]
    match = _HTML_META_CHARSET_RE.search(head) or _HTML_META_HTTP_EQUIV_RE.search(head)
    if match:
        declared = match.group(1).decode("ascii", "ignore").strip().lower()
        if declared not in _HTML_CHARSET_WHITELIST:
            raise ValueError(
                f"HTML 声明了不支持的编码「{declared}」，仅支持 UTF-8/GBK/GB2312/GB18030；"
                "请将文件另存为 UTF-8 后重新上传"
            )
    candidates: list[str] = []
    if raw.startswith(b"\xef\xbb\xbf"):
        candidates.append("utf-8-sig")
    if declared:
        candidates.append(_HTML_CHARSET_WHITELIST[declared])
    candidates.append("utf-8")
    if _HTML_CHARSET_WHITELIST.get(declared or "") not in {"gbk", "gb2312", "gb18030"}:
        candidates.extend(["gbk", "gb18030"])
    for encoding in candidates:
        try:
            return raw.decode(encoding, errors="strict"), (encoding if encoding != "utf-8-sig" else "utf-8")
        except (UnicodeDecodeError, LookupError):
            continue
    raise ValueError("HTML 编码无法识别：不是有效的 UTF-8/GBK/GB2312/GB18030 文本，请另存为 UTF-8 后重新上传")


class _HTMLStructureParser(HTMLParser):
    """只读 DOM 语义的静态解析：提取可见文字、标题路径、表单控件、链接与原生约束；
    跳过 script/style/template/隐藏子树；不执行任何代码、不访问任何资源。
    模型上下文（unit.text）允许解析器生成的结构标记；evidence 条目只含原 HTML
    可见文字与属性值（docs/plans/31 P0-2：证据按原子条目逐条匹配，拒绝跨控件拼接）。"""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.units: list[dict] = []
        self.forms: list[dict] = []
        self.links: list[dict] = []
        self.heading_count = 0
        self.link_count = 0
        self.form_count = 0
        self.control_count = 0
        self.script_count_ignored = 0
        self.external_resource_count_ignored = 0
        self.visible_text_chars = 0
        self.node_count = 0
        self.truncated = False
        self._heading_stack: list[tuple[int, str]] = []
        self._seg: list[str] = []
        self._skip_depth = 0
        self._hidden_depth = 0
        self._in_head = False
        self._in_title = False
        self._in_form = False
        self._pending_label = ""
        self._pending_select: dict | None = None
        self._pending_options: list[str] = []
        self._pending_option_value: str | None = None

    # --- 基础设施 ---

    def _seg_text(self) -> str:
        return re.sub(r"\s+", " ", "".join(self._seg)).strip()

    def _heading_path(self) -> list[str]:
        return [text for _, text in self._heading_stack]

    def _flush_seg(self) -> None:
        text = self._seg_text()
        self._seg = []
        if not text:
            return
        if self.visible_text_chars >= _HTML_MAX_VISIBLE_CHARS:
            self.truncated = True
            return
        self.visible_text_chars += len(text)
        # 可见文字段本身即原子证据条目（docs/plans/31 P0-2·b）：
        # 正文段落与标题/控件/链接一样都是原文，逐条匹配、不拼接。
        self.units.append({"kind": "text", "text": text, "heading_path": list(self._heading_path()), "evidence": [text]})

    def _capture_label_from_seg(self) -> bool:
        """包裹式 <label>文案<input></label>：控件前的短文本视为标签（≤30 字启发式）。"""
        text = self._seg_text()
        if not self._pending_label and text and len(text) <= 30:
            self._pending_label = text
            self._seg = []
            return True
        return False

    def _add_control(self, summary: str, evidence: list[str]) -> None:
        self._flush_seg()
        if self.truncated:
            return
        self.control_count += 1
        self.units.append(
            {
                "kind": "control",
                "text": summary,
                "heading_path": list(self._heading_path()),
                "evidence": evidence,
            }
        )
        if self._in_form and self.forms:
            self.forms[-1]["controls"].append(summary)

    @staticmethod
    def _attr(attrs: list[tuple[str, str | None]], name: str) -> str | None:
        for key, value in attrs:
            if key.lower() == name and value is not None:
                return unescape(value)
        return None

    @staticmethod
    def _has_attr(attrs: list[tuple[str, str | None]], name: str) -> bool:
        return any(key.lower() == name for key, _value in attrs)

    def _record_external(self, tag: str, attrs) -> None:
        url_attrs = _HTML_URL_ATTRS.get(tag)
        if not url_attrs:
            return
        for key, value in attrs:
            if key.lower() in url_attrs and value and value.strip().startswith(("http://", "https://", "//")):
                self.external_resource_count_ignored += 1

    # --- 事件 ---

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if self._skip_depth:
            self._skip_depth += 1
            return
        if self._hidden_depth:
            self._hidden_depth += 1
            return
        self.node_count += 1
        if self.node_count > _HTML_MAX_NODES:
            raise ValueError(f"HTML 结构过大（超过 {_HTML_MAX_NODES} 个节点），已停止解析")
        if tag in _HTML_SKIP_TAGS:
            self._skip_depth = 1
            self._flush_seg()
            if tag == "script":
                self.script_count_ignored += 1
            self._record_external(tag, attrs)
            return
        if tag == "head":
            self._flush_seg()
            self._in_head = True
            return
        if self._in_head:
            if tag == "title":
                self._seg = []
                self._in_title = True
            return
        if tag == "form":
            self._flush_seg()
            self.form_count += 1
            self._in_form = True
            self.forms.append({"heading_path": list(self._heading_path()), "controls": []})
            self._record_external(tag, attrs)
            return
        if self._has_attr(attrs, "hidden") or (self._attr(attrs, "aria-hidden") or "").lower() == "true":
            self._flush_seg()
            self._hidden_depth = 1
            return
        if tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            self._flush_seg()
            self.heading_count += 1
            return
        if tag == "label":
            self._flush_seg()
            self._pending_label = ""
            return
        if tag in {"input", "textarea", "select"}:
            self._capture_label_from_seg()
            self._flush_seg()
            self._handle_field(tag, attrs)
            return
        if tag == "button":
            self._capture_label_from_seg()
            self._flush_seg()
            return
        if tag == "option":
            self._flush_seg()
            self._pending_option_value = self._attr(attrs, "value")
            return
        if tag == "a":
            self._flush_seg()
            href = self._attr(attrs, "href") or ""
            self._record_external(tag, attrs)
            if href.strip():
                self.link_count += 1
                self.links.append({"text": "", "href": href})
            return
        if tag == "br":
            self._flush_seg()
            return
        self._record_external(tag, attrs)
        if tag in _HTML_BLOCK_BREAK_TAGS:
            self._flush_seg()

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if self._skip_depth:
            self._skip_depth -= 1
            return
        if self._hidden_depth:
            self._hidden_depth -= 1
            return
        if tag == "head":
            self._in_head = False
            return
        if self._in_head and tag == "title":
            self._in_title = False
            self.title = self._seg_text()
            self._seg = []
            return
        if tag == "form":
            self._flush_seg()
            self._in_form = False
            return
        if tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            text = self._seg_text()
            self._seg = []
            level = int(tag[1])
            while self._heading_stack and self._heading_stack[-1][0] >= level:
                self._heading_stack.pop()
            self._heading_stack.append((level, text))
            if text:
                if self.visible_text_chars < _HTML_MAX_VISIBLE_CHARS:
                    self.visible_text_chars += len(text)
                self.units.append(
                    {
                        "kind": "heading",
                        "text": f"{'#' * level} {text}",
                        "heading_path": list(self._heading_path()),
                        "evidence": [text],
                    }
                )
            return
        if tag == "label":
            self._pending_label = self._seg_text()
            self._seg = []
            return
        if tag == "button":
            text = self._seg_text()
            self._seg = []
            if text:
                label = f"{self._pending_label} {text}".strip() if self._pending_label else text
                self._add_control(f"按钮：{label}", [label, text])
            self._pending_label = ""
            return
        if tag == "option":
            text = self._seg_text()
            self._seg = []
            if self._pending_select is not None and text:
                self._pending_options.append(text)
                if self._pending_option_value and self._pending_option_value != text:
                    self._pending_options.append(f"value={self._pending_option_value}")
            self._pending_option_value = None
            return
        if tag == "select":
            self._flush_select()
            return
        if tag == "a":
            text = self._seg_text()
            self._seg = []
            if text and self.links and not self.links[-1]["text"]:
                self.links[-1]["text"] = text
                self.units.append(
                    {
                        "kind": "link",
                        "text": f"链接「{text}」→ {self.links[-1]['href']}",
                        "heading_path": list(self._heading_path()),
                        "evidence": [text],
                    }
                )
            return
        if tag in _HTML_BLOCK_BREAK_TAGS:
            self._flush_seg()

    def handle_data(self, data):
        if self._skip_depth or self._hidden_depth:
            return
        if self._in_title:
            self._seg.append(data)
            return
        if self._in_head:
            return
        self._seg.append(data)

    # --- 控件与收尾 ---

    def _handle_field(self, tag: str, attrs) -> None:
        if self._attr(attrs, "type") == "hidden":
            self._pending_label = ""
            return
        name = self._attr(attrs, "name") or ""
        placeholder = self._attr(attrs, "placeholder") or ""
        label = self._pending_label
        evidence: list[str] = [
            value
            for value in (placeholder, self._attr(attrs, "aria-label"), self._attr(attrs, "alt"), self._attr(attrs, "title"))
            if value
        ]
        for attr_name in _HTML_CONSTRAINT_ATTRS:
            if attr_name == "required":
                if self._has_attr(attrs, "required"):
                    evidence.append("required")
            else:
                value = self._attr(attrs, attr_name)
                if value is not None:
                    evidence.append(f"{attr_name}={value}")
        if tag == "input":
            field_type = self._attr(attrs, "type") or "text"
            parts = [f"标签「{label}」" if label else "", f"输入框（{field_type}）", f"name={name}" if name else ""]
            if placeholder:
                parts.append(f"placeholder=「{placeholder}」")
            if "required" in evidence:
                parts.append("required")
            for attr_name in ("minlength", "maxlength", "pattern", "min", "max", "step"):
                value = self._attr(attrs, attr_name)
                if value is not None:
                    parts.append(f"{attr_name}={value}")
            self._add_control("，".join(part for part in parts if part), evidence)
            self._pending_label = ""
            return
        if tag == "textarea":
            parts = [f"标签「{label}」" if label else "", "多行输入框", f"name={name}" if name else ""]
            if placeholder:
                parts.append(f"placeholder=「{placeholder}」")
            if "required" in evidence:
                parts.append("required")
            for attr_name in ("minlength", "maxlength"):
                value = self._attr(attrs, attr_name)
                if value is not None:
                    parts.append(f"{attr_name}={value}")
            self._add_control("，".join(part for part in parts if part), evidence)
            self._pending_label = ""
            return
        self._pending_select = {"label": label, "name": name, "required": "required" in evidence, "evidence": evidence}
        self._pending_options = []
        self._pending_label = ""

    def _flush_select(self) -> None:
        select = self._pending_select
        if select is None:
            return
        options = list(self._pending_options)
        parts = [f"标签「{select['label']}」" if select["label"] else "", "下拉框", f"name={select['name']}" if select["name"] else ""]
        if select["required"]:
            parts.append("required")
        if options:
            parts.append("选项：" + "、".join(options))
        self._pending_select = None
        self._pending_options = []
        self._add_control("，".join(part for part in parts if part), list(select["evidence"]) + options)

    def finalize(self) -> dict:
        self._flush_seg()
        self._flush_select()
        sections: list[dict] = []
        by_path: dict[tuple, dict] = {}
        for unit in self.units:
            key = tuple(unit.get("heading_path") or ())
            section = by_path.get(key)
            if section is None:
                section = {"heading_path": list(key), "text": "", "evidence_text": []}
                by_path[key] = section
                sections.append(section)
            section["text"] = f"{section['text']}\n{unit['text']}".strip() if section["text"] else unit["text"]
            for entry in unit.get("evidence") or []:
                if entry and entry not in section["evidence_text"]:
                    section["evidence_text"].append(entry)
        spa_shell_suspect = bool(
            self.visible_text_chars < 100 and (self.script_count_ignored >= 3 or self.node_count > 100)
        )
        warnings = []
        if self.truncated:
            warnings.append("可见文字超过上限，已截断")
        if spa_shell_suspect:
            warnings.append("疑似客户端渲染原型：可读内容过少且脚本较多，请上传离线导出包/静态 HTML")
        return {
            "parser_version": "html-v1",
            "title": self.title,
            "text": "\n".join(
                unit["text"] for unit in self.units if unit["kind"] in {"text", "heading", "control", "link"}
            ),
            "sections": sections,
            "forms": self.forms,
            "links": self.links,
            "diagnosis": {
                "title": self.title,
                "visible_text_chars": self.visible_text_chars,
                "heading_count": self.heading_count,
                "link_count": self.link_count,
                "form_count": self.form_count,
                "control_count": self.control_count,
                "script_count_ignored": self.script_count_ignored,
                "external_resource_count_ignored": self.external_resource_count_ignored,
                "spa_shell_suspect": spa_shell_suspect,
                "warnings": warnings,
            },
        }


def extract_html(data) -> dict:
    """HTML 静态解析（docs/plans/31）：bytes→字符集探测链；str→已解码源码（重解析路径）；
    只读 DOM 语义，不执行脚本、不联网、不渲染。返回解析投影（source 键供 raw 列）。"""
    source, charset = _html_decode(data)
    parser = _HTMLStructureParser()
    parser.feed(source)
    parser.close()
    parsed = parser.finalize()
    parsed["charset"] = charset
    parsed["diagnosis"]["charset"] = charset
    parsed["source"] = source
    return parsed


# ---------- ZIP 原型包（docs/plans/31 阶段 B） ----------

_ZIP_MAX_MEMBERS = 5000
_ZIP_MAX_UNPACKED_BYTES = 200 * 1024 * 1024
_ZIP_MAX_PAGES = 500
_ZIP_MAX_PAGE_HTML_BYTES = 5 * 1024 * 1024
_ZIP_MAX_TOTAL_HTML_BYTES = 50 * 1024 * 1024
_ZIP_COMPRESSION_RATIO_LIMIT = 200
_ZIP_RATIO_MIN_FILE_BYTES = 1024 * 1024
_ZIP_RUNTIME_DIRS = ("resources/", "plugins/", "data/", "__macosx/")
_ZIP_HTML_EXTS = (".html", ".htm")


def _zip_member_name(info) -> str:
    """成员名解码（易用性）：UTF-8 标志直接使用；否则 zipfile 已按 cp437 解码，
    常见两类真实 zip：①UTF-8 字节但未置标志（macOS/多数现代工具）；②GBK 字节（中文 Windows 工具）。
    以 cp437 可逆回编码后依次尝试 utf-8、gbk 严格解码还原真实名，均失败保持原样。"""
    name = info.filename
    if info.flag_bits & 0x800:
        return name
    try:
        raw = name.encode("cp437")
    except UnicodeEncodeError:
        return name
    for encoding in ("utf-8", "gbk"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return name


def _zip_member_safe(info) -> str:
    """防路径穿越：拒绝绝对路径与 .. 跳级（docs/plans/31 阶段 B 安全约束）。"""
    normalized = _zip_member_name(info).replace("\\", "/")
    if normalized.startswith("/") or re.match(r"^[A-Za-z]:/", normalized):
        raise ValueError("压缩包内存在绝对路径成员，已拒绝（路径穿越防护）")
    if ".." in normalized.split("/"):
        raise ValueError("压缩包内存在 .. 跳级路径成员，已拒绝（路径穿越防护）")
    return normalized


def _extract_html_zip_from_bytes(raw: bytes) -> dict:
    try:
        archive = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile as exc:
        raise ValueError("不是有效的 ZIP 压缩包，请重新导出后上传") from exc
    try:
        infos = archive.infolist()
        member_count = sum(1 for i in infos if not i.is_dir())
        unpacked_bytes = sum(i.file_size for i in infos)
        if member_count > _ZIP_MAX_MEMBERS:
            raise ValueError(f"压缩包成员过多（{member_count} 个，上限 {_ZIP_MAX_MEMBERS}），请拆分后上传")
        if unpacked_bytes > _ZIP_MAX_UNPACKED_BYTES:
            raise ValueError(
                f"压缩包解压后总量过大（{unpacked_bytes // (1024 * 1024)} MB，上限 "
                f"{_ZIP_MAX_UNPACKED_BYTES // (1024 * 1024)} MB），请移除图片/视频等大资源后上传"
            )

        pages: list[dict] = []
        assets_ignored = 0
        runtime_ignored = 0
        warnings: list[str] = []
        total_html_bytes = 0

        for info in infos:
            if info.is_dir():
                continue
            name = _zip_member_safe(info)
            lower = name.lower()
            if lower.startswith(_ZIP_RUNTIME_DIRS):
                runtime_ignored += 1
                continue
            if info.flag_bits & 0x1:
                raise ValueError("压缩包内有加密文件，无法解析；请导出未加密的原型包后上传")
            if (
                info.file_size > _ZIP_RATIO_MIN_FILE_BYTES
                and info.compress_size > 0
                and info.file_size / info.compress_size > _ZIP_COMPRESSION_RATIO_LIMIT
            ):
                raise ValueError("压缩包压缩比异常（疑似压缩炸弹），已拒绝解析")
            if not lower.endswith(_ZIP_HTML_EXTS):
                assets_ignored += 1
                continue
            if len(pages) >= _ZIP_MAX_PAGES:
                raise ValueError(f"压缩包内页面过多（超过 {_ZIP_MAX_PAGES} 页），请拆分后上传")
            if info.file_size > _ZIP_MAX_PAGE_HTML_BYTES:
                warnings.append(f"页面 {name} 超过 {_ZIP_MAX_PAGE_HTML_BYTES // (1024 * 1024)} MB，已跳过")
                continue
            total_html_bytes += info.file_size
            if total_html_bytes > _ZIP_MAX_TOTAL_HTML_BYTES:
                raise ValueError(
                    f"压缩包内页面源码总量过大（超过 {_ZIP_MAX_TOTAL_HTML_BYTES // (1024 * 1024)} MB），请拆分后上传"
                )
            page_bytes = archive.read(info)
            try:
                page = extract_html(page_bytes)
            except ValueError as exc:
                warnings.append(f"页面 {name} 解析失败（{exc}），已跳过")
                continue
            page_title = (page.get("title") or "").strip() or name.rsplit("/", 1)[-1]
            if not (page["diagnosis"].get("visible_text_chars") or page["diagnosis"].get("control_count")):
                warnings.append(f"页面 {name} 无可见文字与控件，已跳过")
                continue
            pages.append(
                {
                    "path": name,
                    "title": page_title,
                    "charset": page.get("charset"),
                    "parsed": page,
                }
            )
    finally:
        archive.close()

    if not pages:
        raise ValueError(
            "压缩包内未找到可解析的 HTML 页面（若是 Axure `.rp` 源文件，请先在 Axure 中『发布 → 生成 HTML 文件』后打包上传；"
            "若是 AI 生成的代码项目，请导出/构建为静态 HTML 后打包）"
        )

    entry = next(
        (page for page in pages if page["path"].lower().split("/")[-1] in {"index.html", "index.htm"}),
        pages[0],
    )
    return _build_html_zip_projection(entry, pages, runtime_ignored, assets_ignored, warnings)


def _build_html_zip_projection(entry: dict, pages: list[dict], runtime_ignored: int, assets_ignored: int, warnings: list[str]) -> dict:
    """把各页面解析投影合并为与 html 类型同构的投影（chunker/证据链路零改动复用）。"""
    sections: list[dict] = []
    text_parts: list[str] = []
    page_summaries: list[dict] = []
    total = {
        "control_count": 0,
        "link_count": 0,
        "heading_count": 0,
        "visible_text_chars": 0,
        "form_count": 0,
        "script_count_ignored": 0,
    }
    for page in pages:
        page_title = page["title"]
        diagnosis = page["parsed"]["diagnosis"]
        text_parts.append(f"页面：{page_title}\n{page['parsed']['text']}")
        for section in page["parsed"].get("sections") or []:
            path = list(section.get("heading_path") or [])
            if path and path[0] == page_title:
                heading_path = path
            else:
                heading_path = [page_title] + path
            sections.append(
                {
                    "heading_path": heading_path,
                    "text": section.get("text") or "",
                    "evidence_text": list(section.get("evidence_text") or []),
                }
            )
        page_summaries.append(
            {
                "path": page["path"],
                "title": page_title,
                "charset": page.get("charset"),
                "visible_text_chars": diagnosis.get("visible_text_chars", 0),
                "heading_count": diagnosis.get("heading_count", 0),
                "link_count": diagnosis.get("link_count", 0),
                "form_count": diagnosis.get("form_count", 0),
                "control_count": diagnosis.get("control_count", 0),
                "script_count_ignored": diagnosis.get("script_count_ignored", 0),
                "spa_shell_suspect": diagnosis.get("spa_shell_suspect", False),
            }
        )
        for key in total:
            total[key] += diagnosis.get(key, 0) or 0
    manifest_pages = [
        {"path": page["path"], "charset": page.get("charset"), "source": page["parsed"]["source"]}
        for page in pages
    ]
    return {
        "parser_version": "htmlzip-v1",
        "title": entry["title"],
        "entry_page": entry["path"],
        "text": "\n\n".join(text_parts),
        "sections": sections,
        "pages": page_summaries,
        "diagnosis": {
            "title": entry["title"],
            "entry_page": entry["path"],
            "page_count": len(pages),
            "asset_files_ignored": assets_ignored,
            "runtime_files_ignored": runtime_ignored,
            "total_html_bytes": sum(len(p["source"].encode("utf-8")) for p in manifest_pages),
            "spa_shell_suspect": any(p["spa_shell_suspect"] for p in page_summaries),
            "warnings": warnings,
            **total,
        },
        "source": json.dumps({"parser": "htmlzip-v1", "pages": manifest_pages}, ensure_ascii=False),
    }


def _extract_html_zip_from_manifest(manifest_text: str) -> dict:
    """重解析路径：Document.raw 存的页面清单 JSON（str 输入禁止再编码，GBK 页面重解析不变）。"""
    try:
        manifest = json.loads(manifest_text)
    except (json.JSONDecodeError, TypeError) as exc:
        raise ValueError("HTML 原型包版本数据损坏，请删除后重新上传") from exc
    pages = []
    warnings = []
    for item in manifest.get("pages") or []:
        source = item.get("source") or ""
        if not source.strip():
            continue
        try:
            page = extract_html(source)
        except ValueError as exc:
            warnings.append(f"页面 {item.get('path')} 解析失败（{exc}），已跳过")
            continue
        page_title = (page.get("title") or "").strip() or (item.get("path") or "").rsplit("/", 1)[-1]
        pages.append({"path": item.get("path") or "", "title": page_title, "charset": item.get("charset"), "parsed": page})
    if not pages:
        raise ValueError("HTML 原型包内没有可解析的页面，请删除后重新上传")
    entry = next(
        (page for page in pages if page["path"].lower().split("/")[-1] in {"index.html", "index.htm"}),
        pages[0],
    )
    return _build_html_zip_projection(entry, pages, 0, 0, warnings)


def extract_html_zip(data) -> dict:
    """ZIP 原型包静态摄取（docs/plans/31 阶段 B）：内存解压、防穿越/压缩炸弹、资源目录不落库、
    按 index.html 构建页面清单；bytes=压缩包原始字节；str=已存页面清单 JSON（重解析路径）。"""
    if isinstance(data, str):
        return _extract_html_zip_from_manifest(data)
    return _extract_html_zip_from_bytes(bytes(data))


def _safe_cell(value):
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def extract_pdf(data: bytes) -> dict:
    import pdfplumber

    pages = []
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for index, page in enumerate(pdf.pages, start=1):
            text = page.extract_text() or ""
            tables = page.extract_tables() or []
            pages.append({"page": index, "text": text, "tables": tables})
    return {
        "page_count": len(pages),
        "pages": pages,
        "text": "\n".join(page["text"] for page in pages),
    }


def extract_docx(data: bytes) -> dict:
    import docx
    from docx.oxml.ns import qn
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    document = docx.Document(io.BytesIO(data))
    paragraphs = []
    sections = []
    for paragraph in document.paragraphs:
        style = paragraph.style.name if paragraph.style else ""
        paragraphs.append({"text": paragraph.text, "style": style})
        if style.lower().startswith("heading"):
            match = re.search(r"(\d+)", style)
            level = int(match.group(1)) if match else 1
            sections.append({"level": level, "title": paragraph.text.strip()})
    tables = [[[cell.text for cell in row.cells] for row in table.rows] for table in document.tables]
    # 按正文原始顺序重建段落与表格序列（document.paragraphs 不含表格内段落，tables 与正文顺序无法对应）。
    # 表格单元格：换行替换为空格；合并单元格（水平/垂直）只取首次出现的 tc，后续重复位置填空串保持列对齐。
    ordered_blocks = []
    for child in document.element.body.iterchildren():
        if child.tag == qn("w:p"):
            paragraph = Paragraph(child, document)
            style = paragraph.style.name if paragraph.style else ""
            ordered_blocks.append({"type": "paragraph", "text": paragraph.text, "style": style})
        elif child.tag == qn("w:tbl"):
            table = Table(child, document)
            seen = set()
            rows = []
            for row in table.rows:
                cells = []
                for cell in row.cells:
                    # 合并单元格（水平/垂直）会多次返回同一 tc；lxml 代理对象 id 不稳定（GC 重建），
                    # 用 XML 结构路径做稳定去重键，重复位置填空串保持列对齐。
                    key = cell._tc.getroottree().getpath(cell._tc)
                    if key in seen:
                        cells.append("")
                    else:
                        seen.add(key)
                        cells.append((cell.text or "").replace("\n", " ").strip())
                rows.append(cells)
            ordered_blocks.append({"type": "table", "rows": rows})
    # 下游本机起草只识别正文段落和简单单元格。不要把未展开的修订、嵌套表或图片
    # 误作已核对的完整权限表。结构复杂的原文仍保留，普通文档分析可继续使用。
    unsupported = {qn("w:" + name) for name in (
        "ins", "del", "moveFrom", "moveTo", "sdt", "txbxContent", "drawing", "object", "pict",
        "fldChar", "fldSimple", "vanish", "footnoteReference", "endnoteReference", "altChunk",
        "vMerge", "hMerge", "gridSpan", "gridBefore", "gridAfter",
    )}
    incomplete = (any(node.tag in unsupported for node in document.element.body.iter())
                  or sum(1 for _ in document.element.body.iter(qn("w:tbl"))) != len(tables))
    return {
        **({"unrepresented_body": True} if incomplete else {}),
        "paragraphs": paragraphs,
        "sections": sections,
        "tables": tables,
        "ordered_blocks": ordered_blocks,
        "text": "\n".join(paragraph["text"] for paragraph in paragraphs),
    }


def extract_xlsx(data: bytes) -> dict:
    import openpyxl

    workbook = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    sheets = []
    for worksheet in workbook.worksheets:
        rows = [[_safe_cell(cell) for cell in row] for row in worksheet.iter_rows(values_only=True)]
        sheets.append({"name": worksheet.title, "rows": rows})
    return {"sheet_count": len(sheets), "sheets": sheets}


def extract_markdown(text: str) -> dict:
    sections = []
    current = None
    for line in text.splitlines():
        if line.startswith("#"):
            level = len(line) - len(line.lstrip("#"))
            current = {"level": level, "title": line.lstrip("#").strip(), "content": []}
            sections.append(current)
        elif current is not None:
            current["content"].append(line)
        else:
            sections.append({"level": 0, "title": "", "content": [line]})
    return {"sections": sections, "line_count": len(text.splitlines()), "text": text}


def extract_text(text: str) -> dict:
    return {"line_count": len(text.splitlines()), "text": text}


IMAGE_OCR_PROMPT = (
    "请识别这张图片中的全部文字与结构，用 Markdown 输出。"
    "如果包含表格，请还原为 Markdown 表格；如果是流程图/界面截图，请描述其结构与字段。"
    "只输出识别结果，不要臆造图片中不存在的内容。"
)


def extract_image(data: bytes, mime: str = "image/png") -> dict:
    from app.core.llm_client import call_vision

    text = call_vision(IMAGE_OCR_PROMPT, data, mime=mime, max_tokens=3000)
    if not (text or "").strip():
        raise RuntimeError("图片未识别出内容（可能是纯图形，或当前模型不支持视觉）")
    return {"text": text, "recognized": True, "chars": len(text), "line_count": len(text.splitlines())}


def extract_legacy_doc(data: bytes) -> dict:
    import os
    import subprocess
    import tempfile

    handle, path = tempfile.mkstemp(suffix=".doc")
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
        try:
            completed = subprocess.run(
                ["textutil", "-convert", "txt", "-stdout", path],
                capture_output=True,
                timeout=60,
            )
        except FileNotFoundError as exc:
            raise RuntimeError("当前系统不支持 .doc 转换，请先另存为 .docx 后上传") from exc
        if completed.returncode != 0 or not completed.stdout.strip():
            raise RuntimeError("旧版 .doc 转换失败，请另存为 .docx 后上传")
        text = completed.stdout.decode("utf-8", "replace")
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
    return {"text": text, "line_count": len(text.splitlines())}


def _split_top_level(body: str) -> list[str]:
    parts = []
    depth = 0
    current = ""
    quote: str | None = None
    prev = ""
    for char in body:
        if quote is not None:
            current += char
            if char == quote and prev != "\\":
                quote = None
        elif char in ("'", '"', "`"):
            quote = char
            current += char
        elif char == "(":
            depth += 1
            current += char
        elif char == ")":
            depth -= 1
            current += char
        elif char == "," and depth == 0:
            parts.append(current)
            current = ""
        else:
            current += char
        prev = char
    if current.strip():
        parts.append(current)
    return parts


def _parse_column(part: str) -> dict | None:
    part = part.strip()
    if not part:
        return None
    upper = part.upper()
    if upper.startswith(("PRIMARY KEY", "UNIQUE", "KEY ", "INDEX ", "CONSTRAINT", "FOREIGN KEY", "CHECK")):
        return None
    tokens = part.split()
    if len(tokens) < 2:
        return None
    name = tokens[0].strip('`"[]')
    rest = " ".join(tokens[1:])
    type_match = re.match(r"([A-Za-z]+(?:\([^)]*\))?(?:\s+UNSIGNED)?)", rest)
    column_type = type_match.group(1) if type_match else rest.split()[0]
    default_match = re.search(r"DEFAULT\s+('([^']*)'|\S+)", rest, re.IGNORECASE)
    comment_match = re.search(r"COMMENT\s+'([^']*)'", rest, re.IGNORECASE)
    return {
        "name": name,
        "type": column_type,
        "nullable": "NOT NULL" not in rest.upper(),
        "default": default_match.group(1) if default_match else None,
        "comment": comment_match.group(1) if comment_match else "",
        "primary_key": "PRIMARY KEY" in upper,
    }


def extract_sql(text: str) -> dict:
    tables = []
    errors = []
    pattern = re.compile(
        # 表尾允许任意表选项（ENGINE/CHARSET/...）直到分号，兼容 mysqldump 标准导出格式；
        # 表尾不含括号，避免在 VARCHAR(64) 这类列定义的右括号处误截断
        r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[`\"\[]?(\w+)[`\"\]]?\s*\((.*?)\)[^;()]*?;",
        re.IGNORECASE | re.DOTALL,
    )
    for match in pattern.finditer(text):
        name = match.group(1)
        body = match.group(2)
        columns = []
        constraints = []
        try:
            for part in _split_top_level(body):
                column = _parse_column(part)
                if column:
                    columns.append(column)
                elif part.strip():
                    constraints.append(part.strip())
            tables.append({"name": name, "columns": columns, "constraints": constraints})
        except Exception as exc:  # noqa: BLE001
            errors.append(f"表 {name} 解析失败: {exc}")
    if not tables and "CREATE TABLE" in text.upper():
        errors.append("检测到 CREATE TABLE 但未能解析，可能是语法不受支持")
    return {"tables": tables, "table_count": len(tables), "errors": errors, "text": text}
