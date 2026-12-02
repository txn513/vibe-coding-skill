"""test_hook_r70_detect.py — commit-msg hook 的检出型行为（spec: move-r70-out-of-extension）

用**真 git repo + 真 hook** 跑，不用字符串断言代替（Skill-R-D-73：禁幽灵测试）。

判据只有一条：message 里有没有 `Vibe-Commit:` trailer。
- 有 → 放行（这是 vibe commit 产生的提交）
- 没有 → 拦（裸提交，绕过了 review + verify gate）

豁免：merge（MERGE_HEAD 存在）/ 复制来的提交（已带 trailer）/ 逃生舱。
"""
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import install_precommit_hook as iph  # noqa: E402

GIT = "git"

# 逃生舱的环境变量名从模板里取（模板用 SKIP_VAR="..." 间接引用）。
# 注意：必须按行取赋值行 —— 注释里也出现过同名 + "=1" 的字样，按 split 会取到空串。
_SKIP_NAME = re.search(r'^SKIP_VAR="([^"]+)"', iph.HOOK_CONTENT, re.M).group(1)


class HookDetectTest(unittest.TestCase):
    """每个用例都在临时真 repo 里装真 hook、跑真 git commit。"""

    def setUp(self) -> None:
        # 隔离：tests/test_workflow.py:19 在**模块导入时**设了逃生舱环境变量
        # 且永不清除 → 逃生舱被永久打开 → 本文件的「应被拦」用例全变红。
        # 门禁类测试不能依赖全局环境（Skill-R-D-70 测试环境隔离）。
        # 用 patch.dict 精确撤销该变量，退出时自动还原。
        env_patcher = mock.patch.dict(
            os.environ, {_SKIP_NAME: ""}, clear=False
        )
        env_patcher.start()
        self.addCleanup(env_patcher.stop)
        self.repo = Path(tempfile.mkdtemp(prefix="hookv2-"))
        self.addCleanup(shutil.rmtree, self.repo, True)
        self._git("init", "-q", ".")
        self._git("config", "user.email", "t@t")
        self._git("config", "user.name", "t")
        self.hook = self.repo / ".git" / "hooks" / "commit-msg"
        self.hook.write_text(iph.HOOK_CONTENT, encoding="utf-8")
        self.hook.chmod(self.hook.stat().st_mode | stat.S_IXUSR)
        self.n = 0

    def _git(self, *args):
        return subprocess.run(
            [GIT, *args], cwd=self.repo, capture_output=True, text=True
        )

    def _write_and_add(self):
        self.n += 1
        (self.repo / "f.txt").write_text("content-%d\n" % self.n, encoding="utf-8")
        self._git("add", "f.txt")

    def _seed_base(self):
        if self._git("rev-parse", "--verify", "HEAD").returncode != 0:
            self._write_and_add()
            self._git("commit", "-m", "feat: base\n\nVibe-Commit: yes")
        return self._git("rev-parse", "HEAD").stdout.strip()

    # ── 主体判据 ────────────────────────────────────────────────────────────
    def test_commit_with_trailer_is_allowed(self):
        """有 Vibe-Commit trailer → 放行（这就是 vibe commit 产生的提交）。"""
        self._write_and_add()
        r = self._git("commit", "-m", "feat: x\n\nVibe-Commit: yes")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self._git("rev-list", "--count", "HEAD").stdout.split()), 1)

    def test_commit_without_trailer_is_blocked(self):
        """无 trailer → 拦（rc=1），且提示是中文 + 有修复步骤。"""
        self._write_and_add()
        r = self._git("commit", "-m", "feat: x")
        self.assertEqual(r.returncode, 1)
        self.assertIn("提交被拒", r.stderr)
        self.assertIn("git reset --soft HEAD~1", r.stderr)

    def test_blocked_commit_leaves_workspace_intact(self):
        """被拦时现场无损：提交对象未产生、暂存区保留、文件在盘。"""
        self._write_and_add()
        r = self._git("commit", "-m", "feat: x")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(self._git("rev-list", "--all").stdout.strip(), "")
        self.assertIn("f.txt", self._git("diff", "--cached", "--name-only").stdout)
        self.assertTrue((self.repo / "f.txt").exists())

    def test_trailer_must_be_at_line_start(self):
        """trailer 必须在行首（git trailer 语义）—— 行中提到不算数。"""
        self._write_and_add()
        r = self._git("commit", "-m", "feat: x\n\nsee Vibe-Commit: yes for details")
        self.assertEqual(r.returncode, 1, "trailer 不在行首时应被拦")

    # ── 豁免 ────────────────────────────────────────────────────────────────
    def test_merge_commit_is_exempt(self):
        """merge commit 豁免（MERGE_HEAD 存在）—— 合并天然不是「作者提交」。"""
        base = self._seed_base()
        self._git("checkout", "-q", "-b", "side", base)
        (self.repo / "s.txt").write_text("s\n", encoding="utf-8")
        self._git("add", "s.txt")
        self._git("commit", "-m", "feat: side\n\nVibe-Commit: yes")
        main = self._git("branch", "--format=%(refname:short)").stdout.split()[0]
        self._git("checkout", "-q", main)
        (self.repo / "m.txt").write_text("m\n", encoding="utf-8")
        self._git("add", "m.txt")
        self._git("commit", "-m", "feat: main\n\nVibe-Commit: yes")
        r = self._git("merge", "--no-ff", "side", "-m", "Merge branch side")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_cherry_pick_of_foreign_commit_is_allowed(self):
        """cherry-pick 复制原 message（含 trailer）→ 放行。

        注意：必须从**不含该提交**的分支 cherry-pick，否则 git 自己就报
        "previous cherry-pick is now empty"（那是 git 的判定，与 hook 无关）。
        """
        base = self._seed_base()
        self._git("checkout", "-q", "-b", "victimbranch", base)
        self._write_and_add()
        self._git("commit", "-m", "feat: victim\n\nVibe-Commit: yes")
        victim = self._git("rev-parse", "HEAD").stdout.strip()
        main = self._git("branch", "--format=%(refname:short)").stdout.split()[0]
        self._git("checkout", "-q", main)
        (self.repo / "o.txt").write_text("o\n", encoding="utf-8")
        self._git("add", "o.txt")
        self._git("commit", "-m", "feat: other\n\nVibe-Commit: yes")
        r = self._git("cherry-pick", victim)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_escape_hatch_still_works(self):
        """逃生舱语义不变（环境变量置 1 → 放行）。"""
        self._write_and_add()
        env = dict(os.environ)
        env[_SKIP_NAME] = "1"
        r = subprocess.run(
            [GIT, "commit", "-m", "feat: x"],
            cwd=self.repo, capture_output=True, text=True, env=env,
        )
        self.assertEqual(r.returncode, 0, r.stderr)

    # ── amend ───────────────────────────────────────────────────────────────
    def test_amend_without_trailer_is_blocked(self):
        """amend 换 message（去 trailer）→ 拦（改了 message 就该重走门禁）。"""
        self._write_and_add()
        self._git("commit", "-m", "feat: x\n\nVibe-Commit: yes")
        r = self._git("commit", "--amend", "-m", "feat: amended")
        self.assertEqual(r.returncode, 1, r.stderr)

    def test_amend_keeping_trailer_is_allowed(self):
        """amend 保留 trailer → 放行。"""
        self._write_and_add()
        self._git("commit", "-m", "feat: x\n\nVibe-Commit: yes")
        r = self._git("commit", "--amend", "-m", "feat: amended\n\nVibe-Commit: yes")
        self.assertEqual(r.returncode, 0, r.stderr)

    # ── installer：升级旧版 / 不动陌生 hook ────────────────────────────────
    def test_installer_upgrades_v1_hook(self):
        """F15：旧版模板（v1，无 marker）→ installer 升级为 v2。"""
        self.hook.write_text(
            "#!/bin/bash\n# Vibe Coding commit-msg hook (Rule 53 enforcement)\n"
            'if ! grep -q "^Vibe-Commit:" "$1"; then exit 1; fi\n',
            encoding="utf-8",
        )
        rc = iph.install_hook(str(self.repo))
        self.assertEqual(rc, 0)
        content = self.hook.read_text(encoding="utf-8")
        self.assertIn(iph.HOOK_MARKER, content)
        self.assertIn("MERGE_HEAD", content)

    def test_installer_upgrades_v2_hook(self):
        """已有 v2 模板 → 幂等重装，仍是 v2。"""
        rc = iph.install_hook(str(self.repo))
        self.assertEqual(rc, 0)
        self.assertIn(iph.HOOK_MARKER, self.hook.read_text(encoding="utf-8"))

    def test_installer_refuses_foreign_hook(self):
        """陌生（用户自定义）hook → 拒绝覆盖（不破坏用户内容）。"""
        foreign = "#!/bin/bash\necho custom\n"
        self.hook.write_text(foreign, encoding="utf-8")
        rc = iph.install_hook(str(self.repo))
        self.assertEqual(rc, 1)
        self.assertEqual(self.hook.read_text(encoding="utf-8"), foreign)


if __name__ == "__main__":
    unittest.main()
