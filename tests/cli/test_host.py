import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from cli_source import SRC  # noqa: F401
from launcher import host, jdk_find, jdk_rule, prevue_plan as plan, seats, server_records, toolchain_libs  # noqa: E402
from launcher.process import checksum  # noqa: E402
from launcher.runtime import toolchain  # noqa: E402

SLEEP = [sys.executable, "-c", "import time; time.sleep(60)"]


class Shared(unittest.TestCase):
    def test_저장소_키는_두_곳이_같고_projects_아래의_이름_하나다(self):
        repo = str(Path(tempfile.gettempdir()).resolve() / "app")
        key = seats.repo_key(repo)
        self.assertEqual(key, plan.repo_key(repo))
        self.assertEqual(Path("projects", key).parent, Path("projects"))

    def test_저장소_밖의_파일은_모듈_없음으로_끝난다(self):
        with tempfile.TemporaryDirectory() as repo, tempfile.TemporaryDirectory() as other:
            self.assertIsNone(plan.module_of(repo, os.path.join(other, "A.kt")))

    def test_끝난_프로세스는_없다고_답한다(self):
        child = subprocess.Popen(SLEEP, **host.own_group())
        self.addCleanup(child.wait)
        self.assertEqual(server_records.signal0(child.pid), "ok")
        host.end_process(child.pid)
        child.wait(10)
        self.assertEqual(server_records.signal0(child.pid), "esrch")

    def test_묶음을_끝내면_손자까지_끝난다(self):
        nested = "import subprocess, sys; c = subprocess.Popen(%r); print(c.pid, flush=True); c.wait()" % (SLEEP,)
        child = subprocess.Popen([sys.executable, "-c", nested], stdout=subprocess.PIPE, text=True, **host.own_group())
        self.addCleanup(child.stdout.close)
        grandchild = int(child.stdout.readline())
        host.end_group(child.pid)
        child.wait(10)
        deadline = time.monotonic() + 10
        while server_records.signal0(grandchild) == "ok" and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual(server_records.signal0(grandchild), "esrch")

    def test_체크섬은_내용이_같으면_같다(self):
        self.assertEqual(checksum(b"a"), checksum(b"a"))
        self.assertNotEqual(checksum(b"a"), checksum(b"b"))

    def test_클래스패스는_운영체제의_구분자로_나뉜다(self):
        with tempfile.TemporaryDirectory() as dist:
            (Path(dist) / "server").mkdir()
            (Path(dist) / "server/prevue-env").write_text('PREVUE_CP="$DIST/server/prevue.jar:$HOME/lib/a.jar"\n', encoding="utf-8")
            jars = toolchain(Path(dist))["PREVUE_CP"].split(os.pathsep)
        self.assertEqual([Path(jar) for jar in jars], [Path(dist) / "server/prevue.jar", Path.home() / "lib/a.jar"])


@unittest.skipUnless(host.WINDOWS, "윈도우")
class Windows(unittest.TestCase):
    def test_저장소_키에_드라이브_문자의_콜론이_남지_않는다(self):
        self.assertEqual(seats.repo_key(r"C:\work\app"), "C__work_app")

    def test_드라이브_문자의_대소문자가_달라도_같은_저장소다(self):
        folder = os.path.abspath(tempfile.gettempdir())
        self.assertEqual(seats.absolute(folder[0].lower() + folder[1:]), seats.absolute(folder[0].upper() + folder[1:]))

    def test_서버_상태의_역슬래시_경로에서_저장소_키를_읽는다(self):
        raw = json.dumps({"overlay": r"C:\Users\a\.prevue\projects\C__work_app\server\8791\overlay\app"})
        self.assertEqual(seats.key_of_status(raw), "C__work_app")

    def test_JDK_는_java_exe_로_찾고_Android_Studio_가_먼저다(self):
        with tempfile.TemporaryDirectory() as programs:
            for place, version in (("Android/Android Studio/jbr", "21.0.1"), ("Java/jdk-25", "25.0.1")):
                home = Path(programs) / place
                (home / "bin").mkdir(parents=True)
                (home / "bin/java.exe").write_bytes(b"")
                (home / "release").write_text('JAVA_VERSION="%s"\n' % version)
            env = {"ProgramFiles": programs, "LOCALAPPDATA": programs, "USERPROFILE": programs}
            places = jdk_find.search_places(env)
            self.assertEqual(jdk_find.find(*places), (os.path.join(programs, "Android", "Android Studio", "jbr"), "ok"))
            self.assertEqual(len(jdk_find.installed(*places)), 2)

    def test_명령줄을_읽어_서버인지_가린다(self):
        child = subprocess.Popen([*SLEEP, "prevue.server.MainKt", "--port", "8799"], **host.own_group())
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        command = server_records.command_of(child.pid)
        self.assertTrue(server_records.ours(command, 8799))
        self.assertIn(command, toolchain_libs.running_cmdlines())

    def test_데몬_로그의_역슬래시_경로로_저장소를_알아본다(self):
        log = "2026-12-23T10:00:00.000+0900 [DEBUG] Received command: Build{id=1, currentDir=C:\\work\\app\\sub}\n"
        self.assertEqual(len(jdk_rule.repo_build_times(log, r"C:\work\app")), 1)
        self.assertEqual(jdk_rule.repo_build_times(log, r"C:\work\ap"), [])

    def test_닫힌_포트는_기다리지_않고_비었다고_답한다(self):
        with socket.socket() as taken:
            taken.bind(("127.0.0.1", 0))
            taken.listen()
            port = taken.getsockname()[1]
            self.assertFalse(host.nobody_listens(port))
        started = time.monotonic()
        self.assertEqual(seats.request(port, "/status", 2), ("", "", seats.REFUSED))
        self.assertLess(time.monotonic() - started, 1)

    def test_남이_연_파일은_닫힐_때까지_기다려_바꾼다(self):
        with tempfile.TemporaryDirectory() as folder:
            target, fresh = Path(folder) / "state.json", Path(folder) / "fresh"
            target.write_text("old")
            fresh.write_text("new")
            reader = target.open()
            threading.Timer(0.3, reader.close).start()
            host.patiently(lambda: fresh.replace(target))
            self.assertEqual(target.read_text(), "new")


if __name__ == "__main__":
    unittest.main()
