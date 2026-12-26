#!/usr/bin/env python3
"""Copy the contents of Hik-Connect's Personal Album to HCMFarm on macOS."""

import argparse
from collections import deque
import fcntl
import os
from pathlib import Path
import subprocess
import sys
from time import monotonic
from urllib.parse import unquote, urlsplit


HIK_APP = Path('/Applications/HikConnect.app')
HIK_BUNDLE = 'com.hikvision.hikconnect'
FINDER_BUNDLE = 'com.apple.finder'
DESTINATION = Path.home() / 'Desktop' / 'Hik-Connect Album' / 'HCMFarm'
SELECT_ALL = ('Select All', 'Unselect All', 'Deselect All')
SHARE = ('image manage share', 'Share')


class ExportError(Exception):
    pass


def pause(seconds):
    # NSWorkspace updates the foreground application as the Cocoa run loop runs.
    AppKit.NSRunLoop.currentRunLoop().runUntilDate_(AppKit.NSDate.dateWithTimeIntervalSinceNow_(seconds))


def wait_for(check, seconds, interval=0.2):
    deadline = monotonic() + seconds
    while True:
        result = check()
        if result or monotonic() >= deadline:
            return result
        pause(interval)


def attribute(element, name):
    error, value = ax.AXUIElementCopyAttributeValue(element, name, None)
    return value if error == ax.kAXErrorSuccess else None


def label_is(element, labels):
    for name in ('AXDescription', 'AXTitle', 'AXIdentifier', 'AXValue'):
        value = attribute(element, name)
        if isinstance(value, str) and value.strip().casefold() in labels:
            return True
    return False


def find_element(root, labels):
    labels = {label.casefold() for label in labels}
    pending = deque((root,)) if root is not None else deque()
    while pending:
        element = pending.popleft()
        if label_is(element, labels):
            return element
        pending.extend(attribute(element, 'AXChildren') or ())
    return None


class MacApp:
    def __init__(self, bundle_id):
        self.bundle_id = bundle_id

    def frontmost(self):
        app = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
        if app is not None and app.bundleIdentifier() == self.bundle_id:
            return app
        return None

    def require_frontmost(self):
        app = self.frontmost()
        if app is None:
            raise ExportError('Beklenen pencere önde olmadığı için aktarım durdu.')
        return app.processIdentifier()

    def window(self):
        app = self.frontmost()
        if app is None:
            return None
        element = ax.AXUIElementCreateApplication(app.processIdentifier())
        window = attribute(element, 'AXFocusedWindow') or attribute(element, 'AXMainWindow')
        if window is not None:
            return window
        windows = attribute(element, 'AXWindows') or ()
        return next(iter(windows), None)

    def find(self, labels):
        return find_element(self.window(), labels)

    def require(self, labels, display_name, seconds=8):
        element = wait_for(lambda: self.find(labels), seconds)
        if element is None:
            raise ExportError(f'Hik-Connect ekranında {display_name} bulunamadı.')
        return element

    def transition(self, control, trigger_labels, target_labels, target_name):
        self.click(control)
        # Hik-Connect can publish the new screen in AX while it is still animating.
        pause(0.45)
        target = wait_for(lambda: self.find(target_labels), 1.5)
        if target is not None:
            return target
        unchanged_control = self.find(trigger_labels)
        if unchanged_control is not None:
            self.click(unchanged_control)
            pause(0.45)
        return self.require(target_labels, target_name)

    def click(self, element):
        pid = self.require_frontmost()
        enabled = attribute(element, 'AXEnabled')
        if enabled is not None and not enabled:
            raise ExportError('Beklenen Hik-Connect düğmesi devre dışı.')
        actions_error, actions = ax.AXUIElementCopyActionNames(element, None)
        if actions_error == ax.kAXErrorSuccess and 'AXPress' in (actions or ()):
            if ax.AXUIElementPerformAction(element, 'AXPress') == ax.kAXErrorSuccess:
                return

        # Some Hik-Connect rows are exposed as text and accept a click at their center.
        position = attribute(element, 'AXPosition')
        size = attribute(element, 'AXSize')
        if position is None or size is None:
            raise ExportError('Hik-Connect öğesinin tıklanabilir konumu okunamadı.')
        has_origin, origin = ax.AXValueGetValue(position, ax.kAXValueCGPointType, None)
        has_dimensions, dimensions = ax.AXValueGetValue(size, ax.kAXValueCGSizeType, None)
        if not has_origin or not has_dimensions or dimensions.width <= 0 or dimensions.height <= 0:
            raise ExportError('Hik-Connect öğesinin tıklanabilir konumu geçersiz.')
        point = (origin.x + dimensions.width / 2, origin.y + dimensions.height / 2)
        for event_type in (Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp):
            event = Quartz.CGEventCreateMouseEvent(None, event_type, point, Quartz.kCGMouseButtonLeft)
            Quartz.CGEventPostToPid(pid, event)

    def paste(self):
        pid = self.require_frontmost()
        for key_down in (True, False):
            event = Quartz.CGEventCreateKeyboardEvent(None, 0x09, key_down)  # ANSI V
            Quartz.CGEventSetFlags(event, Quartz.kCGEventFlagMaskCommand)
            Quartz.CGEventPostToPid(pid, event)


def enter_album(hik):
    starting_labels = (*SELECT_ALL, 'Edit', 'Personal Album', 'Personal Space')
    start = wait_for(lambda: hik.find(starting_labels) or hik.find(('Home',)), 12)
    if start is None:
        raise ExportError('Hik-Connect ekranında Personal Album yolu bulunamadı.')
    if label_is(start, {'home'}):
        start = hik.transition(start, ('Home',), ('Personal Space',), 'Personal Space')
    if label_is(start, {'personal space'}):
        start = hik.transition(start, ('Personal Space',), ('Personal Album',), 'Personal Album')
    if label_is(start, {'personal album'}):
        hik.transition(start, ('Personal Album',), ('Pictures and Videos',), 'Pictures and Videos')


def copy_album(hik, pasteboard):
    if not HIK_APP.is_dir():
        raise ExportError(f'Hik-Connect bulunamadı. Beklenen konum {HIK_APP}.')
    subprocess.run(['open', '-a', str(HIK_APP)], check=True)
    if not wait_for(hik.frontmost, 8):
        raise ExportError('Hik-Connect açılamadı veya pencere öne gelmedi.')
    enter_album(hik)
    if hik.find(('Empty list',)) is not None and not wait_for(
        lambda: hik.find(('Empty list',)) is None, 1
    ):
        print('Personal Album boş. Aktarılacak dosya yok.')
        return None

    edit_or_select = hik.require(('Edit', *SELECT_ALL), 'Edit veya Select All')
    if label_is(edit_or_select, {'edit'}):
        edit_or_select = hik.transition(edit_or_select, ('Edit',), SELECT_ALL, 'Select All')
    if label_is(edit_or_select, {'select all'}):
        hik.transition(edit_or_select, ('Select All',), ('Unselect All', 'Deselect All'), 'Unselect All')

    share = hik.require(SHARE, 'Paylaş')
    hik.click(share)
    pause(0.45)
    copy = hik.require(('Copy',), 'Copy', seconds=20)
    previous_change = pasteboard.changeCount()
    hik.click(copy)
    if not wait_for(lambda: pasteboard.changeCount() != previous_change, 30):
        raise ExportError('Copy işleminden sonra pano güncellenmedi. Finder’a yapıştırılmadı.')
    return pasteboard.changeCount()


def folder_is_open(finder, destination):
    window = finder.window()
    if window is None or attribute(window, 'AXTitle') != destination.name:
        return False
    document = attribute(window, 'AXDocument')
    if isinstance(document, str) and document.startswith('file:'):
        open_path = Path(unquote(urlsplit(document).path))
        return open_path.resolve() == destination.resolve()
    return True


def folder_files(destination):
    result = {}
    with os.scandir(destination) as entries:
        for entry in entries:
            if entry.name.startswith('.') or not entry.is_file(follow_symlinks=False):
                continue
            try:
                info = entry.stat(follow_symlinks=False)
            except FileNotFoundError:
                continue
            result[entry.name] = (info.st_ino, info.st_size, info.st_mtime_ns)
    return result


def wait_for_copy(finder, destination, before):
    last_snapshot = before
    last_change = monotonic()
    deadline = last_change + 120
    while monotonic() < deadline:
        window = finder.window()
        if window is not None and (attribute(window, 'AXModal') or attribute(window, 'AXSheets')):
            raise ExportError('Finder bir onay bekliyor. Açılan uyarıda kopyalama kararını ver.')
        current = folder_files(destination)
        if current != last_snapshot:
            last_snapshot = current
            last_change = monotonic()
        changed = sum(
            metadata[1] > 0 and before.get(name) != metadata
            for name, metadata in current.items()
        )
        if changed and monotonic() - last_change >= 3:
            return changed
        pause(0.5)
    raise ExportError('Finder’a yapıştırma gönderildi fakat hedef klasörde tamamlanan aktarım doğrulanamadı.')


def export(destination):
    if not destination.is_dir():
        raise ExportError(f'Hedef klasör bulunamadı veya erişilemiyor. {destination}')
    if not ax.AXIsProcessTrusted():
        raise ExportError(
            'Sistem Ayarları → Gizlilik ve Güvenlik → Device Control and Data Access '
            '(Erişilebilirlik izni) bölümünde '
            'Terminal’e izin ver. Ardından Terminal’i yeniden açıp scripti tekrar çalıştır.'
        )

    pasteboard = AppKit.NSPasteboard.generalPasteboard()
    print('Hik-Connect albümü kontrol ediliyor…', flush=True)
    copied_change = copy_album(MacApp(HIK_BUNDLE), pasteboard)
    if copied_change is None:
        return

    finder = MacApp(FINDER_BUNDLE)
    subprocess.run(['open', str(destination)], check=True)
    if not wait_for(lambda: folder_is_open(finder, destination), 10):
        raise ExportError(f'Finder’da hedef klasör doğrulanamadı. {destination}')
    before = folder_files(destination)
    if pasteboard.changeCount() != copied_change:
        raise ExportError('Yapıştırmadan önce pano içeriği değişti. Scripti yeniden çalıştır.')

    print('Finder’a yapıştırılıyor…', flush=True)
    finder.paste()
    count = wait_for_copy(finder, destination, before)
    print(f'Hedef klasörde {count} yeni veya güncellenmiş dosya görüldü. {destination}')


def main():
    parser = argparse.ArgumentParser(description='Hik-Connect Personal Album içeriğini Finder ile aktarır.')
    parser.add_argument('--hedef', type=Path, default=DESTINATION, help='Hedef klasör (varsayılan HCMFarm).')
    args = parser.parse_args()

    if sys.platform != 'darwin':
        parser.exit(1, 'Bu script yalnızca macOS’ta çalışır.\n')
    global AppKit, ax, Quartz
    try:
        import AppKit
        import ApplicationServices as ax
        import Quartz
    except ImportError:
        parser.exit(1, 'PyObjC gerekli. python3 -m pip install pyobjc-framework-ApplicationServices\n')

    try:
        with open(__file__, 'rb') as script:
            try:
                fcntl.flock(script, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise ExportError('Bir albüm aktarımı zaten çalışıyor.') from error
            export(args.hedef.expanduser().absolute())
    except (ExportError, OSError, subprocess.CalledProcessError) as error:
        parser.exit(1, f'Aktarım durdu. {error}\n')


if __name__ == '__main__':
    main()
