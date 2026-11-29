"""Tracked native component builder for isolated tests/acceptance staging; never an installed-library fallback."""
import hashlib
import os
from pathlib import Path
import platform
import shutil
import subprocess

DIRECTORY_FAULT = '''#undef fsync
#define _FILE_OFFSET_BITS 64
#define _TIME_BITS 64
#include <errno.h>
#include <sys/stat.h>
#include <unistd.h>
static int fail_directory, failures;
void fixture_fail_directory(int enabled){fail_directory=enabled;failures=0;}
int fixture_directory_failures(void){return failures;}
int fixture_fsync(int fd){struct stat st;if(fail_directory&&!fstat(fd,&st)&&S_ISDIR(st.st_mode)){failures++;errno=EIO;return -1;}return fsync(fd);}
'''

def digest(data):
    return hashlib.sha256(data).hexdigest()


def elf_identity(data, architecture):
    if architecture == 'arm':
        expected = (1, 40)
    elif architecture == 'host':
        expected = {'x86_64': (2, 62), 'aarch64': (2, 183), 'armv7l': (1, 40)}.get(platform.machine())
    else:
        expected = None
    if expected is None or len(data) < 20 or data[:4] != b'\x7fELF' or data[5] != 1 or (data[4], int.from_bytes(data[18:20], 'little')) != expected:
        raise ValueError('component ELF class/machine does not match its explicit runtime')
    return expected


def stage_source(target, data):
    if target.is_symlink():
        raise ValueError('native fixture source is a link')
    if not target.exists():
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        try:
            done = 0
            while done < len(data):
                try:
                    count = os.write(fd, data[done:])
                except InterruptedError:
                    continue
                if count <= 0 or count > len(data) - done:
                    raise OSError('native fixture source short write')
                done += count
        finally:
            os.close(fd)
    if target.read_bytes() != data:
        raise ValueError('staged native component source differs')


def build_component(directory, compiler='cc', source_dir=None, require_limited=True, architecture='host', directory_fault=False):
    """Capture C/header/binding once, compile matching ELF+exports, return (library, source/tool/binary receipt).

    Output must be in an owned fixture directory. Reusing byte-identical staged sources is allowed; overwriting a
    different source or an existing library is refused. Compile/export/architecture failure raises, never skips.
    The optional syscall shim faults only calls through this library, not a process-wide fsync interposer.
    """
    directory, source_dir = Path(directory), Path(source_dir or Path(__file__).resolve().parent)
    directory.mkdir(parents=True, exist_ok=True)
    library = directory / 'libflip-atomic.so'
    if library.exists() or library.is_symlink():
        raise FileExistsError('native fixture library already exists')
    inputs = {}
    for leaf in ('flip_atomic.c', 'flip_write_file.h', 'flip_atomic.py'):
        data = (source_dir / leaf).read_bytes(); target = directory / leaf
        stage_source(target, data)
        inputs[leaf] = digest(data)
    sources, flags = [directory / 'flip_atomic.c'], []
    if directory_fault:
        shim = directory / 'directory_fault.c'
        stage_source(shim, DIRECTORY_FAULT.encode())
        inputs[shim.name] = digest(DIRECTORY_FAULT.encode()); sources.append(shim); flags = ['-Dfsync=fixture_fsync']
    command = [compiler, '-shared', '-fPIC', '-O2', '-Wall', '-Wextra', '-Werror', *flags, *map(str, sources), '-o', str(library)]
    subprocess.run(command, check=True, capture_output=True, text=True)
    binary = library.read_bytes(); identity = elf_identity(binary, architecture)
    reader = 'arm-linux-gnueabihf-readelf' if architecture == 'arm' else 'readelf'
    symbols = subprocess.check_output([reader, '--dyn-syms', '--wide', str(library)], text=True)
    exports = {fields[-1] for row in symbols.splitlines() if len(fields := row.split()) >= 8 and fields[3] == 'FUNC' and fields[4] == 'GLOBAL' and fields[6] != 'UND'}
    required = {'flip_atomic_write_file', 'flip_atomic_rewrite_file', 'flip_atomic_write_owned_file'}
    if require_limited:
        required.add('flip_atomic_write_limited_file')
    if directory_fault:
        required.update(('fixture_fail_directory', 'fixture_directory_failures'))
    if not required <= exports:
        raise ValueError('native component export missing')
    compiler_path = Path(shutil.which(compiler)).resolve()
    receipt = dict(source_sha256=inputs, architecture=architecture, ELF_class=identity[0], ELF_machine=identity[1], compiler=str(compiler_path), compiler_sha256=digest(compiler_path.read_bytes()), compiler_version=subprocess.check_output([compiler, '--version'], text=True).splitlines()[0], command=command, required_exports=sorted(required), symbols_sha256=digest(symbols.encode()), sha256=digest(binary), directory_fault=directory_fault)
    return library, receipt


def component_environment(binding, source_dir=None, *, directory_fault=False):
    """Context for existing isolated suites: build once, select only that library, restore env/cache on every exit."""
    import contextlib
    import tempfile
    from unittest.mock import patch
    source_dir = Path(source_dir or Path(__file__).resolve().parent)
    if Path(binding.__file__).resolve() != (source_dir / 'flip_atomic.py').resolve():
        raise ValueError('test binding did not come from its tracked source directory')
    @contextlib.contextmanager
    def enabled():
        with tempfile.TemporaryDirectory(prefix='native-component-test-') as temporary:
            library, receipt = build_component(temporary, source_dir=source_dir, directory_fault=directory_fault)
            previous = binding._native
            binding._native = None
            try:
                with patch.dict(os.environ, FLIP_ATOMIC_LIBRARY=str(library)):
                    yield library, receipt
            finally:
                binding._native = previous
    return enabled()
