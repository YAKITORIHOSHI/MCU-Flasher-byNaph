"""Secret Keys: named values a sketch uses without writing them into its files.

Three stores. Builds use two of them; for a name in both, the sketch's own key wins unless the sketch
prefers the computer's (``priority``, in its own ``secret_keys.json``, which Clean never touches):
- Local Keys (this sketch): ``<sketch>/.mcu_flasher_build_cache/secret_keys.json``, no other sketch reads it.
- Global Keys (all sketches on this computer): ``secret-keys/global.json`` in the app's data.
- Cloud Keys: the signed-in account's ``secret_vault``, kept like a wallet: no build reads it. A key goes
  into a build once it is added to Local or Global Keys from there (``copy_from_cloud``). Values are
  sealed with the vault's own random key, kept beside them, so they are as private as the account. Each
  sign-in copies them here, sealed with this computer's key; sign-out removes the copy.

Each value is sealed with AES-GCM under this computer's key (Windows Credential Manager on Windows,
a 0600 file in the app's data elsewhere), so a copied sketch folder carries only ciphertext. A build
gets only the keys its sources name: C/C++ as macros from a forced include, MicroPython as
``secret_keys.py`` sent with the program. Neither ever lands in the sketch's own files.
"""
from __future__ import annotations

import ast
import base64
import hashlib
import hmac
import json
import math
import os
import re
import sys
import threading
from pathlib import Path

NAME = re.compile(r"[A-Z_][A-Z0-9_]{0,63}\Z")
LOCAL_FILE = "secret_keys.json"
HEADER = "mcu_secret_keys.h"
MODULE = "secret_keys"
MAX_VALUE = 4096
_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_key_lock = threading.Lock()
_computer_key_cache: bytes | None = None


class SecretKeyError(RuntimeError):
    """A user-facing Secret Keys problem."""


def name_problem(name: str) -> str:
    if not NAME.match(name or ""):
        return "Use 1–64 capital letters, digits and underscores, not starting with a digit (e.g. WIFI_SSID)."
    if name.startswith("MCU_"):
        return "Names starting with MCU_ are reserved for MCU Flasher."
    return ""


# Datatypes -------------------------------------------------------------------------------------
# A key's type decides how a build writes its value: a typed C/C++ macro, a MicroPython value.

DEFAULT_TYPE = "const char*"  # Keys saved before types existed were text.
CPP_TYPES = ("const char*", "char[]", "String", "std::string", "char", "bool", "boolean", "byte",
             "unsigned char", "short", "unsigned short", "int", "unsigned int", "word", "long",
             "unsigned long", "long long", "unsigned long long", "int8_t", "uint8_t", "int16_t", "uint16_t",
             "int32_t", "uint32_t", "int64_t", "uint64_t", "size_t", "float", "double", "IPAddress", "uint8_t[]")
PY_TYPES = ("str", "bytes", "bytearray", "int", "float", "complex", "bool", "list", "tuple", "dict", "set",
            "frozenset")
TYPES = (("Arduino C++", CPP_TYPES), ("MicroPython", tuple("py:" + name for name in PY_TYPES)))
_KNOWN_TYPES = {type_ for _group, types in TYPES for type_ in types}
_INTEGERS = {  # (signed, bits) on the widest board each type builds for; MicroPython's int has no limit.
    "byte": (False, 8), "unsigned char": (False, 8), "uint8_t": (False, 8), "int8_t": (True, 8),
    "short": (True, 16), "int16_t": (True, 16), "unsigned short": (False, 16), "uint16_t": (False, 16),
    "word": (False, 16), "int": (True, 32), "long": (True, 32), "int32_t": (True, 32),
    "unsigned int": (False, 32), "unsigned long": (False, 32), "uint32_t": (False, 32), "size_t": (False, 32),
    "long long": (True, 64), "int64_t": (True, 64), "unsigned long long": (False, 64), "uint64_t": (False, 64),
    "py:int": None,
}
_PY_LITERALS = {"py:list": (list, "[1, 2, 3]"), "py:tuple": (tuple, "(1, 2)"), "py:dict": (dict, '{"ssid": "lab"}'),
                "py:set": (set, "{1, 2}"), "py:frozenset": (set, "{1, 2}")}


def type_label(type_: str) -> str:
    return type_[3:] + " (MicroPython)" if type_.startswith("py:") else type_


def literals(type_: str, value: str) -> tuple[str | None, str]:
    """The value as C/C++ writes it (None when C/C++ has no such value) and as MicroPython does.
    Raises SecretKeyError when the value does not fit the type."""
    label, text = type_label(type_), value.strip()
    if type_ in ("const char*", "char[]", "py:str"):
        return _c_text(value), _py_text(value)
    if type_ in ("String", "std::string"):
        return f"{type_}({_c_text(value)})", _py_text(value)
    if type_ in ("py:bytes", "py:bytearray"):
        data = repr(value.encode("utf-8"))
        return _c_text(value), data if type_ == "py:bytes" else f"bytearray({data})"
    if type_ == "char":
        if len(value) != 1 or not value.isascii():
            raise SecretKeyError("A char holds one ASCII character, such as A.")
        quoted = {"'": "\\'", "\\": "\\\\"}.get(value) or (value if value.isprintable() else "\\%03o" % ord(value))
        return f"'{quoted}'", _py_text(value)
    if type_ in ("bool", "boolean", "py:bool"):
        flag = {"true": True, "1": True, "false": False, "0": False}.get(text.lower())
        if flag is None:
            raise SecretKeyError(f"A {label} is true or false.")
        return ("true" if flag else "false"), ("True" if flag else "False")
    if type_ in _INTEGERS:
        try:
            number = int(text, 0)
        except ValueError:
            raise SecretKeyError(f"A {label} holds a whole number, such as 42 or 0x2A.") from None
        if _INTEGERS[type_]:
            signed, bits = _INTEGERS[type_]
            low, high = (-(1 << bits - 1), (1 << bits - 1) - 1) if signed else (0, (1 << bits) - 1)
            if not low <= number <= high:
                raise SecretKeyError(f"A {label} holds {low} to {high}.")
        if not -(1 << 63) <= number < 1 << 64:
            return None, str(number)
        written = f"{number}{'ULL' if number >= 1 << 63 else '' if -(1 << 31) <= number < 1 << 31 else 'LL'}"
        return (f"(({type_}){written})" if _INTEGERS[type_] else written), str(number)
    if type_ in ("float", "double", "py:float"):
        try:
            number = float(text)
        except ValueError:
            number = math.nan
        if not math.isfinite(number):
            raise SecretKeyError(f"A {label} holds a number, such as 3.14.")
        return (repr(number) if type_ == "py:float" else f"(({type_}){number!r})"), repr(number)
    if type_ == "IPAddress":
        parts = text.split(".")
        if len(parts) != 4 or not all(re.fullmatch(r"[0-9]{1,3}", part) and int(part) <= 255 for part in parts):
            raise SecretKeyError("An IPAddress looks like 192.168.1.10.")
        numbers = [str(int(part)) for part in parts]
        return f"IPAddress({', '.join(numbers)})", _py_text(".".join(numbers))
    if type_ == "uint8_t[]":
        tokens = [token for token in re.split(r"[\s,:;-]+", text) if token]
        if not tokens or not all(re.fullmatch(r"(0[xX])?[0-9A-Fa-f]{1,2}", token) for token in tokens):
            raise SecretKeyError("A uint8_t[] holds hex bytes, such as DE:AD:BE:EF or 0x01, 0x02.")
        data = bytes(int(token, 16) for token in tokens)
        return "{" + ", ".join(f"0x{byte:02X}" for byte in data) + "}", repr(data)
    if type_ == "py:complex":
        try:
            number = complex(text.replace(" ", ""))
        except ValueError:
            number = complex(math.nan)
        if not (math.isfinite(number.real) and math.isfinite(number.imag)):
            raise SecretKeyError("A complex looks like 1+2j.")
        return None, repr(number)
    if type_ in _PY_LITERALS:
        kind, example = _PY_LITERALS[type_]
        try:
            data = ast.literal_eval(text)
            # A value Python cannot write back (inf, nan) is no MicroPython literal either.
            fits = isinstance(data, kind) and ast.literal_eval(repr(data)) == data
        except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
            fits = False
        if not fits:
            raise SecretKeyError(f"A {label} is written as Python writes it, such as {example}.")
        return None, (f"frozenset({data!r})" if type_ == "py:frozenset" else repr(data))
    raise SecretKeyError(f"Secret Keys does not know the type {type_}.")


def value_problem(type_: str, value: str) -> str:
    if len(value) > MAX_VALUE:
        return f"A value can hold at most {MAX_VALUE} characters."
    try:
        literals(type_, value)
    except SecretKeyError as error:
        return str(error)
    return ""


def _home() -> Path:
    from src.modules.platform_runtime import app_data_dir
    return app_data_dir() / "secret-keys"


def _aes(key: bytes):
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError:
        raise SecretKeyError("Secret Keys need the cryptography package. "
                             "Restart MCU Flasher so Bootstrap can repair it.") from None
    return AESGCM(key)


def _decode_key(text: str) -> bytes:
    key = base64.b64decode(text.strip(), validate=True)
    if len(key) != 32:
        raise ValueError("wrong key length")
    return key


def _computer_key() -> bytes:
    global _computer_key_cache
    with _key_lock:
        if _computer_key_cache is None:
            _computer_key_cache = _load_computer_key()
        return _computer_key_cache


def _load_computer_key() -> bytes:
    if sys.platform == "win32":
        from main.core.credential_store import CredentialStore, SecureStorageError
        store = CredentialStore()
        try:
            record = store.get("secret-keys") or {}
            if not record.get("key"):
                record = {"key": base64.b64encode(os.urandom(32)).decode("ascii")}
                store.set("secret-keys", record)
            return _decode_key(str(record["key"]))
        except (SecureStorageError, ValueError) as error:
            raise SecretKeyError(f"Windows could not open this computer's Secret Keys: {error}") from None
    path = _home() / "computer.key"
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        # O_EXCL: two windows creating the key at once both keep the first one.
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        try:
            return _decode_key(path.read_text(encoding="ascii"))
        except (OSError, ValueError):
            raise SecretKeyError(f"This computer's Secret Keys file is damaged: {path}") from None
    key = os.urandom(32)
    with os.fdopen(descriptor, "w", encoding="ascii") as handle:
        handle.write(base64.b64encode(key).decode("ascii"))
    return key


def _label(scope: str, name: str) -> bytes:
    # Binds each value to its store and name, so sealed values cannot be swapped between entries.
    return f"mcu-secret:{scope}:{name}".encode("utf-8")


def _seal(key: bytes, value: str, label: bytes) -> str:
    nonce = os.urandom(12)
    return base64.b64encode(nonce + _aes(key).encrypt(nonce, value.encode("utf-8"), label)).decode("ascii")


def _unseal(key: bytes, token, label: bytes) -> str | None:
    try:
        raw = base64.b64decode(str(token), validate=True)
        return _aes(key).decrypt(raw[:12], raw[12:], label).decode("utf-8")
    except SecretKeyError:
        raise
    except Exception:  # Another computer's key, or damaged bytes.
        return None


def local_path(sketch_dir) -> Path:
    from main.core.constants import PROJECT_BUILD_CACHE_DIR
    return Path(sketch_dir) / PROJECT_BUILD_CACHE_DIR / LOCAL_FILE


def _global_path() -> Path:
    return _home() / "global.json"


def _cloud_path() -> Path:
    return _home() / "cloud.json"


def _path(scope: str, sketch_dir=None) -> Path:
    if scope == "local":
        if not sketch_dir:
            raise SecretKeyError("Open a sketch to keep keys for it.")
        return local_path(sketch_dir)
    return _global_path() if scope == "global" else _cloud_path()


def _read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        raise SecretKeyError(f"Secret Keys could not read {path.name}.") from None
    return data if isinstance(data, dict) else {}


def _write(path: Path, data: dict) -> None:
    from main.core.file_utils import hide_generated_directory, write_generated_text
    created = not path.parent.exists()
    path.parent.mkdir(parents=True, exist_ok=True)
    if created and path.parent.name.startswith("."):
        hide_generated_directory(path.parent)
    write_generated_text(path, json.dumps(data, indent=1, sort_keys=True) + "\n")


def _tokens(path: Path) -> dict:
    return _keys_of(_read(path))


def _keys_of(data: dict) -> dict:
    keys = data.get("keys")
    return {name: token for name, token in keys.items() if NAME.match(str(name))} if isinstance(keys, dict) else {}


def _types_of(data: dict) -> dict:
    types = data.get("types")
    return ({name: type_ for name, type_ in types.items() if NAME.match(str(name)) and type_ in _KNOWN_TYPES}
            if isinstance(types, dict) else {})


def entries(scope: str, sketch_dir=None) -> list[tuple[str, str, str | None]]:
    """(name, type, value) for each key of a store; the value is None when another computer saved it."""
    data = _read(_path(scope, sketch_dir))
    keys, types = _keys_of(data), _types_of(data)
    key = _computer_key() if keys else b""
    return [(name, types.get(name, DEFAULT_TYPE), _unseal(key, keys[name], _label(scope, name)))
            for name in sorted(keys)]


def names(scope: str, sketch_dir=None) -> list[str]:
    return sorted(_tokens(_path(scope, sketch_dir)))


def reveal(scope: str, name: str, sketch_dir=None) -> str | None:
    """The value, or None when another computer saved it (or it is damaged)."""
    token = _tokens(_path(scope, sketch_dir)).get(name)
    return None if token is None else _unseal(_computer_key(), token, _label(scope, name))


def _check_value(name: str, value: str, type_: str = DEFAULT_TYPE) -> None:
    problem = name_problem(name) or value_problem(type_, value)
    if problem:
        raise SecretKeyError(problem)


def store(scope: str, name: str, value: str, sketch_dir=None, type_: str = DEFAULT_TYPE) -> None:
    """Save a local or computer-wide key. Cloud keys go through store_cloud."""
    if scope not in ("local", "global"):
        raise SecretKeyError("Cloud keys are saved through the signed-in account.")
    _check_value(name, value, type_)
    path = _path(scope, sketch_dir)
    data = _read(path)
    keys = data.get("keys") if isinstance(data.get("keys"), dict) else {}
    types = data.get("types") if isinstance(data.get("types"), dict) else {}
    keys[name] = _seal(_computer_key(), value, _label(scope, name))
    types[name] = type_
    _write(path, {"schema": 1, **data, "keys": keys, "types": types})


def remove(scope: str, name: str, sketch_dir=None) -> None:
    if scope not in ("local", "global"):
        raise SecretKeyError("Cloud keys are removed through the signed-in account.")
    path = _path(scope, sketch_dir)
    data = _read(path)
    keys = data.get("keys") if isinstance(data.get("keys"), dict) else {}
    types = data.get("types") if isinstance(data.get("types"), dict) else {}
    if keys.pop(name, None) is not None:
        types.pop(name, None)
        _write(path, {**data, "keys": keys, "types": types})


# Cloud Keys ------------------------------------------------------------------------------------

def _account_vault(service) -> tuple[bytes | None, dict]:
    """The signed-in account's vault and its key (None until its first Cloud Key)."""
    if not service.is_authenticated:
        raise SecretKeyError("Sign in to Cloud to use Cloud Keys.")
    vault = service.secret_vault("GET") or {}
    try:
        key = base64.b64decode(str(vault.get("key", "")), validate=True)
    except ValueError:
        key = b""
    return (key if len(key) == 32 else None), vault


def _cache_cloud(service, values: dict, types: dict, password) -> None:
    key = _computer_key()
    _write(_cloud_path(), {"schema": 1, "account": service.account_id,
                           "keys": {name: _seal(key, value, _label("cloud", name)) for name, value in values.items()},
                           "types": {name: types[name] for name in values if name in types},
                           **({"password": password} if isinstance(password, str) else {})})


def _open_vault(vault_key: bytes, vault: dict) -> dict:
    keys = vault.get("keys") if isinstance(vault.get("keys"), dict) else {}
    values = {}
    for name, token in keys.items():
        value = _unseal(vault_key, token, _label("cloud", str(name))) if NAME.match(str(name)) else None
        if value is not None:
            values[str(name)] = value
    return values


def refresh_cloud(service) -> list[str]:
    """Copy the account's Cloud Keys to this computer, sealed with its key, for builds."""
    vault_key, vault = _account_vault(service)
    values = _open_vault(vault_key, vault) if vault_key else {}
    _cache_cloud(service, values, _types_of(vault), vault.get("password"))
    return sorted(values)


def store_cloud(service, name: str, value: str, type_: str = DEFAULT_TYPE) -> None:
    _check_value(name, value, type_)
    vault_key, _vault = _account_vault(service)
    if vault_key is None:  # The account's first Cloud Key gives its vault a key.
        vault_key = os.urandom(32)
        service.secret_vault("PUT", "key", base64.b64encode(vault_key).decode("ascii"))
    service.secret_vault("PUT", "types/" + name, type_)
    service.secret_vault("PUT", "keys/" + name, _seal(vault_key, value, _label("cloud", name)))
    refresh_cloud(service)


def copy_from_cloud(scope: str, name: str, sketch_dir=None) -> str:
    """Add a Cloud Key to Local or Global Keys, with its type, from this computer's copy of the vault.
    Cloud Keys themselves never reach a build: this is how one of them is put to use."""
    if scope not in ("local", "global"):
        raise SecretKeyError("Cloud Keys can be added to Local Keys or Global Keys.")
    data = _read(_cloud_path())
    token = _keys_of(data).get(name)
    if token is None:
        raise SecretKeyError(f"{name} is not in your Cloud Keys.")
    value = _unseal(_computer_key(), token, _label("cloud", name))
    if value is None:
        raise SecretKeyError(f"{name} in Cloud Keys could not be read on this computer. Open Cloud Keys "
                             "to bring your account's keys here again.")
    type_ = _types_of(data).get(name, DEFAULT_TYPE)
    store(scope, name, value, sketch_dir, type_)
    return type_


def remove_cloud(service, name: str) -> None:
    service.secret_vault("DELETE", "keys/" + name)
    service.secret_vault("DELETE", "types/" + name)
    refresh_cloud(service)


# Secret Keys password --------------------------------------------------------------------------
# One per account, asked for at every opening of Secret Keys on every computer. It guards the
# window; the values stay sealed with the vault key, so the account password can replace it.

MIN_PASSWORD = 6
MAX_PASSWORD = 18  # Owner, December 16. Applies to a new password only: older checks still open.


def password_problem(password: str) -> str:
    """Why a new Secret Keys password can't be used, or "" when it can."""
    if not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        return f"Use {MIN_PASSWORD} to {MAX_PASSWORD} characters."
    return ""


def _password_check(password: str, salt: bytes) -> str:
    hashed = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return "scrypt:" + base64.b64encode(salt).decode("ascii") + ":" + base64.b64encode(hashed).decode("ascii")


def password_matches(password: str, check: str) -> bool:
    try:
        salt = base64.b64decode(check.split(":")[1], validate=True)
    except (AttributeError, IndexError, ValueError):
        return False
    return bool(password) and hmac.compare_digest(_password_check(password, salt), check)


def cached_password(account: str | None = None) -> str:
    """This computer's copy of the account's password check, so Secret Keys opens offline too.
    With an account, only that account's check (signed out: the last account's, until sign-out)."""
    try:
        data = _read(_cloud_path())
    except SecretKeyError:
        return ""
    check = data.get("password")
    if account is not None and data.get("account") != account:
        return ""
    return check if isinstance(check, str) else ""


def set_password(service, password: str) -> None:
    problem = password_problem(password)
    if problem:
        raise SecretKeyError(problem)
    if not service.is_authenticated:
        raise SecretKeyError("Sign in to Cloud to set your Secret Keys password.")
    service.secret_vault("PUT", "password", _password_check(password, os.urandom(16)))
    refresh_cloud(service)


def forget_cloud() -> None:
    """Sign-out: this computer no longer holds the account's Cloud Keys."""
    try:
        _cloud_path().unlink()
    except FileNotFoundError:
        pass


# Builds ----------------------------------------------------------------------------------------

# A sketch that declares a name itself keeps it: its own variable wins over a Secret Key of that name.
_C_NOISE = re.compile(r"//[^\n]*|/\*.*?\*/|\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'", re.S)
_PY_NOISE = re.compile(r"#[^\n]*|\"\"\".*?\"\"\"|'''.*?'''|\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'", re.S)
_C_NOT_A_TYPE = ("return", "case", "goto", "sizeof", "delete", "new", "throw", "else", "do", "using",
                 "namespace", "co_return", "co_yield", "if", "while", "for", "switch")


def _quiet(match) -> str:
    """A comment or text literal, emptied but keeping its line breaks."""
    return '""' if match.group(0)[:1] in "\"'" else "\n" * match.group(0).count("\n") or " "


def _declares(text: str, name: str, python: bool) -> bool:
    """Whether this source declares ``name`` itself (a variable, constant, #define or function)."""
    word = re.escape(name)
    if python:
        return bool(re.search(rf"(?m)^[ \t]*(?:{word}\s*(?::[^=\n]*)?=(?!=)|(?:def|class)\s+{word}\b)", text))
    if re.search(rf"(?m)^[ \t]*#[ \t]*define[ \t]+{word}\b", text):
        return True
    declaration = re.compile(
        rf"(?m)(?:^|[;{{}}])[ \t]*"
        rf"(?:(?:static|const|constexpr|volatile|extern|inline|unsigned|signed|long|short|struct)\s+)*"
        rf"(?!(?:{'|'.join(_C_NOT_A_TYPE)})\b)[A-Za-z_][\w:]*(?:\s*<[^;{{}}()]*?>)?(?:\s+const)?"
        rf"(?:\s*[*&]+\s*|\s+)(?:const\s+)?{word}\s*(?:[\[=;({{]|[A-Za-z_]\w*\s*[=;])")
    return bool(declaration.search(text))


def priority(sketch_dir) -> str:
    """The store a build takes a name from when both have it: "local" until the sketch prefers "global"."""
    return "global" if _read(local_path(sketch_dir)).get("priority") == "global" else "local"


def set_priority(sketch_dir, scope: str) -> None:
    if scope not in ("local", "global"):
        raise SecretKeyError("Choose Local Keys or Global Keys.")
    path = _path("local", sketch_dir)
    _write(path, {"schema": 1, **_read(path), "priority": scope})


def build_values(sketch_dir, sources, skipped: list | None = None) -> dict[str, tuple[str, str]]:
    """The keys this sketch's sources name; ``priority`` settles a name in both stores. Cloud Keys are
    left out: they are storage only, until added to Local or Global Keys. Without any store this
    costs two stat calls and no cryptography.

    A key whose name the sketch declares itself is left out, so the sketch's own value is the
    one built in; its name (never its value) goes into ``skipped`` when a list is given."""
    stores = [("local", local_path(sketch_dir)), ("global", _global_path())]
    stores = [(scope, path) for scope, path in stores if path.is_file()]
    if not stores:
        return {}
    if len(stores) == 2 and priority(sketch_dir) == "global":
        stores.reverse()  # The first store with a name gives its value.
    words = set()
    texts = []
    for source in sources:
        try:
            text = Path(source).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        words.update(_WORD.findall(text))
        python = Path(source).suffix.lower() == ".py"
        texts.append(((_PY_NOISE if python else _C_NOISE).sub(_quiet, text), python))
    values = {}
    declared = set()
    for scope, path in stores:
        data = _read(path)
        types = _types_of(data)
        for name, token in _keys_of(data).items():
            if name in words and name not in values and name not in declared:
                if any(_declares(text, name, python) for text, python in texts):
                    declared.add(name)
                    continue
                value = _unseal(_computer_key(), token, _label(scope, name))
                if value is None:
                    where = "Local Keys" if scope == "local" else "Global Keys"
                    raise SecretKeyError(f"The secret key {name} in {where} was saved on another computer. "
                                         "Enter it again in Secret Keys.")
                values[name] = (types.get(name, DEFAULT_TYPE), value)
    if skipped is not None:
        skipped.extend(sorted(declared))
    return values


def digest(values: dict) -> str:
    """Changes whenever a used value does, without revealing it."""
    if not values:
        return ""
    raw = json.dumps(values, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hmac.new(_computer_key(), raw, hashlib.sha256).hexdigest()[:16]


def _escaped(value: str, control) -> str:
    out = []
    for character in value:
        code = ord(character)
        if character in '\\"':
            out.append("\\" + character)
        elif code < 0x20 or code == 0x7F:
            out.append(control(code))
        else:
            out.append(character)
    return '"' + "".join(out) + '"'


def _c_text(value: str) -> str:
    # Octal escapes always take three digits, and \? keeps "??x" from reading as a trigraph.
    return _escaped(value, lambda code: "\\%03o" % code).replace("?", "\\?")


def _py_text(value: str) -> str:
    return _escaped(value, lambda code: "\\x%02x" % code)


def _typed(entry) -> tuple[str, str]:
    return entry if isinstance(entry, tuple) else (DEFAULT_TYPE, entry)


def c_header(values: dict) -> str:
    # As a system header, a compiler's messages point at the sketch and never quote a value from here.
    lines = ["// Generated by MCU Flasher for this build only: never edit, share or commit it.", "#pragma once",
             "#pragma GCC system_header"]
    for name, entry in sorted(values.items()):
        type_, value = _typed(entry)
        literal = literals(type_, value)[0]
        if literal is None:
            raise SecretKeyError(f"The secret key {name} is a {type_label(type_)}, which C/C++ cannot use. "
                                 "Choose an Arduino C++ type for it in Secret Keys.")
        lines.append(f"#define {name} {literal}")
    return "\n".join(lines) + "\n"


def python_module(values: dict) -> str:
    lines = ["# Generated by MCU Flasher for this upload only: never edit, share or commit it."]
    lines += [f"{name} = {literals(*_typed(entry))[1]}" for name, entry in sorted(values.items())]
    return "\n".join(lines) + "\n"


def write_header(directory: Path, values: dict) -> str:
    """Write (or, without keys, remove) the build's header. Returns the define that marks its
    content in the compiler flags: SCons and Arduino CLI never scan a forced include."""
    header = Path(directory) / HEADER
    if not values:
        header.unlink(missing_ok=True)
        return ""
    from main.core.file_utils import write_generated_text
    write_generated_text(header, c_header(values))
    return f"-DMCU_SECRET_KEYS_ID=k{digest(values)}"
