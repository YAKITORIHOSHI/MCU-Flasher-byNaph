"""Own independent WebEngine profiles for sketch HTML and device web pages."""
from __future__ import annotations

from html import escape
import re

from PySide6.QtCore import QBuffer, QIODevice, Qt, QUrl
from PySide6.QtGui import QColor
from PySide6.QtWebEngineCore import (
    QWebEnginePage, QWebEngineProfile, QWebEngineScript, QWebEngineSettings,
    QWebEngineUrlRequestInfo, QWebEngineUrlRequestInterceptor, QWebEngineUrlRequestJob, QWebEngineUrlScheme,
    QWebEngineUrlSchemeHandler,
)
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QMessageBox

from main.core.theme import Theme, get_palette
from main.qt.responsive import show_whole_page
from .serial_links import DEFAULT_PORT, Origin


_PREVIEW_SCHEME = b"mcu-sketch-preview"
_PREVIEW_HOST = "sketch"
_PREVIEW_PATH = "/document"
_PREVIEW_URL = f"{_PREVIEW_SCHEME.decode()}://{_PREVIEW_HOST}{_PREVIEW_PATH}"
_PREVIEW_CSP = (
    "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
    "img-src data: blob:; media-src data: blob:; font-src data:; "
    "connect-src 'none'; form-action 'none'; base-uri 'none'; "
    "frame-src 'none'; worker-src 'none'; object-src 'none'"
)
_DOCTYPE = re.compile(r"\A\s*<!doctype[^>]*>", re.IGNORECASE)


def register_preview_scheme():
    if not QWebEngineUrlScheme.schemeByName(_PREVIEW_SCHEME).name():
        scheme = QWebEngineUrlScheme(_PREVIEW_SCHEME)
        scheme.setSyntax(QWebEngineUrlScheme.Syntax.Host)
        scheme.setFlags(QWebEngineUrlScheme.Flag.NoAccessAllowed)
        QWebEngineUrlScheme.registerScheme(scheme)


def _preview_url(url: QUrl) -> bool:
    return (url.scheme() == _PREVIEW_SCHEME.decode() and url.host() == _PREVIEW_HOST
            and url.path() == _PREVIEW_PATH)


def _offline_document(markup: str) -> str:
    return (f'<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" '
            f'content="{_PREVIEW_CSP}">' + _DOCTYPE.sub("", markup, count=1))


def _preview_document(markup: str) -> bytes:
    inner = _offline_document(markup)
    return ("<!doctype html><meta charset=utf-8><style>html,body,iframe{width:100%;height:100%;"
            "margin:0;border:0;display:block}</style>"
            f'<iframe title="Sketch preview" sandbox="allow-scripts" srcdoc="{escape(inner, quote=True)}">'
            "</iframe>").encode("utf-8")


class _PreviewDocument(QWebEngineUrlSchemeHandler):
    def __init__(self, profile):
        super().__init__(profile)
        self.url = QUrl()
        self.data = b""

    def requestStarted(self, job):
        if job.requestUrl() != self.url:
            job.fail(QWebEngineUrlRequestJob.Error.UrlNotFound)
            return
        buffer = QBuffer(job)
        buffer.setData(self.data)
        buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        job.reply(b"text/html", buffer)


class _RequestGate(QWebEngineUrlRequestInterceptor):
    def __init__(self, profile, origin: Origin | None):
        super().__init__(profile)
        self.origin = origin
        self.enabled = True

    def permits(self, url: QUrl, *, navigation: bool, main: bool) -> bool:
        if not self.enabled:
            return False
        scheme = url.scheme()
        if scheme == "about":
            return url.path() == "blank" or (self.origin is None and not main and url.path() == "srcdoc")
        if not navigation and scheme in {"data", "blob"}:
            return True
        if self.origin is None:
            return main and _preview_url(url)
        if not navigation:
            scheme = {"ws": "http", "wss": "https"}.get(scheme, scheme)
        if scheme not in DEFAULT_PORT or url.userInfo():
            return False
        host = url.host(QUrl.ComponentFormattingOption.FullyEncoded).lower()
        return (scheme, host, url.port(DEFAULT_PORT[scheme])) == self.origin

    def interceptRequest(self, info):
        resource = info.resourceType()
        kind = QWebEngineUrlRequestInfo.ResourceType
        main = resource == kind.ResourceTypeMainFrame
        if not self.permits(info.requestUrl(), navigation=main or resource == kind.ResourceTypeSubFrame, main=main):
            info.block(True)


class _Page(QWebEnginePage):
    def __init__(self, profile, gate, view):
        super().__init__(profile, view)
        self._gate = gate

    def acceptNavigationRequest(self, url, _kind, is_main_frame):
        return self._gate.permits(url, navigation=True, main=is_main_frame)

    def createWindow(self, _kind):
        return None

    def chooseFiles(self, _mode, _old_files, _mime_types):
        return []


class BrowserSurface(QWebEngineView):
    def __init__(self, parent, *, origin: Origin | None = None):
        super().__init__(parent)
        # Qt requires the profile to outlive its pages. Retire them in order.
        self.profile = QWebEngineProfile()
        self.profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.NoCache)
        self.profile.downloadRequested.connect(lambda download: download.cancel())
        self.gate = _RequestGate(self.profile, origin)
        self.profile.setUrlRequestInterceptor(self.gate)
        self.document = None
        self.revision = 0
        if origin is None:
            self.document = _PreviewDocument(self.profile)
            self.profile.installUrlSchemeHandler(_PREVIEW_SCHEME, self.document)
        self.browser_page = _Page(self.profile, self.gate, self)
        self.setPage(self.browser_page)
        self.apply_theme(Theme.active_theme)
        if origin is not None:
            self.browser_page.certificateError.connect(self._certificate_error)
        if hasattr(self.browser_page, "permissionRequested"):
            self.browser_page.permissionRequested.connect(self._deny_permission)
        else:
            self.browser_page.featurePermissionRequested.connect(self._deny_feature)

        settings = self.settings()
        settings.setUnknownUrlSchemePolicy(QWebEngineSettings.UnknownUrlSchemePolicy.DisallowUnknownUrlSchemes)
        attr = QWebEngineSettings.WebAttribute
        for setting in (attr.LocalContentCanAccessFileUrls, attr.LocalContentCanAccessRemoteUrls,
                        attr.JavascriptCanOpenWindows, attr.JavascriptCanAccessClipboard, attr.JavascriptCanPaste,
                        attr.NavigateOnDropEnabled, attr.HyperlinkAuditingEnabled, attr.DnsPrefetchEnabled,
                        attr.PluginsEnabled, attr.PdfViewerEnabled, attr.ErrorPageEnabled,
                        attr.FocusOnNavigationEnabled):
            settings.setAttribute(setting, False)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)

        # ICE can use network paths outside WebEngine's HTTP request interceptor.
        disable_peer_connections = QWebEngineScript()
        disable_peer_connections.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        disable_peer_connections.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        disable_peer_connections.setRunsOnSubFrames(True)
        disable_peer_connections.setSourceCode("""
            for (const name of ['RTCPeerConnection', 'webkitRTCPeerConnection']) {
              Object.defineProperty(window, name, { value: undefined, writable: false, configurable: false });
            }
        """)
        self.browser_page.scripts().insert(disable_peer_connections)
        show_whole_page(self, scrollbar=0 if origin is None else 10)  # The preview's frame scrolls inside itself.

    def _certificate_error(self, error):
        """A board serving HTTPS usually has a self-signed certificate: ask before opening its page."""
        url = error.url()
        if not error.isOverridable() or not self.gate.permits(url, navigation=True, main=True):
            error.rejectCertificate()
            return
        error.defer()
        self._pending_certificate = error
        box = QMessageBox(QMessageBox.Icon.Warning, "Untrusted device certificate",
                          f"{url.host()} uses a certificate this computer does not trust "
                          f"({error.description()}). Boards serving HTTPS usually use a self-signed one.\n\n"
                          "Open this device page anyway?",
                          QMessageBox.StandardButton.Open | QMessageBox.StandardButton.Cancel, self)
        box.setDefaultButton(QMessageBox.StandardButton.Cancel)

        def decide(_result):
            pending, self._pending_certificate = self._pending_certificate, None
            if pending is not None:
                trusted = box.clickedButton() == box.button(QMessageBox.StandardButton.Open)
                (pending.acceptCertificate if trusted else pending.rejectCertificate)()

        box.finished.connect(decide)
        box.open()

    def _deny_permission(self, permission):
        permission.deny()

    def _deny_feature(self, origin, feature):
        self.browser_page.setFeaturePermission(
            origin, feature, QWebEnginePage.PermissionPolicy.PermissionDeniedByUser)

    def render_preview(self, markup: str):
        self._publish_document(_preview_document(markup))

    def _publish_document(self, data: bytes):
        self.document.data = data
        self.revision += 1
        self.document.url = QUrl(f"{_PREVIEW_URL}?revision={self.revision}")
        self.setUrl(self.document.url)

    def apply_theme(self, mode):
        self.browser_page.setBackgroundColor(QColor(get_palette(mode)["BG_DARKEST"]))

    def retire(self):
        if not self.gate.enabled:
            return
        self.gate.enabled = False
        self.stop()
        self.setPage(None)
        self.browser_page.deleteLater()
        self.profile.deleteLater()
        self.deleteLater()
