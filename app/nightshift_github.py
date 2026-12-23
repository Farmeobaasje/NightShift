"""Night Shift's GitHub token in Windows Credential Manager, per Windows user."""
import ctypes as c
from ctypes import wintypes as w
import os

TARGET = 'NightShift/MCP/GitHub'
GENERIC = 1
LOCAL_MACHINE = 2


class Credential(c.Structure):
    _fields_ = [('Flags', w.DWORD), ('Type', w.DWORD), ('TargetName', w.LPWSTR),
                ('Comment', w.LPWSTR), ('LastWritten', w.FILETIME), ('CredentialBlobSize', w.DWORD),
                ('CredentialBlob', c.c_void_p), ('Persist', w.DWORD), ('AttributeCount', w.DWORD),
                ('Attributes', c.c_void_p), ('TargetAlias', w.LPWSTR), ('UserName', w.LPWSTR)]


def read():
    if os.name != 'nt':
        return None
    api = c.WinDLL('Advapi32', use_last_error=True)
    ptr = c.POINTER(Credential)()
    if not api.CredReadW(TARGET, GENERIC, 0, c.byref(ptr)):
        return None
    try:
        item = ptr.contents
        return c.string_at(item.CredentialBlob, item.CredentialBlobSize).decode('utf-16-le')
    finally:
        api.CredFree(ptr)


def save(value):
    if os.name != 'nt':
        raise ValueError('Opslaan vereist Windows.')
    api = c.WinDLL('Advapi32', use_last_error=True)
    raw = value.encode('utf-16-le')
    buf = c.create_string_buffer(raw)
    item = Credential(Type=GENERIC, TargetName=TARGET, UserName='GitHub', Persist=LOCAL_MACHINE,
                      CredentialBlobSize=len(raw), CredentialBlob=c.addressof(buf))
    try:
        if not api.CredWriteW(c.byref(item), 0):
            raise ValueError('Windows kon het GitHub-token niet opslaan.')
    finally:
        c.memset(buf, 0, len(buf))
