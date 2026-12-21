"""Offline setup with stand-ins for gh, git and curl, answers typed on stdin."""
import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_KEY = ROOT / "tests/fixtures/setup/template_results_public.pem"
FAKE_GH = """#!/usr/bin/env bash
echo "$*" >> "$FAKE_SECRETS/gh-args"
case "$*" in
  "auth status") exit 0 ;;
  "repo view --json nameWithOwner -q .nameWithOwner") echo "someone/testers" ;;
  "repo view someone/testers --json visibility -q .visibility") echo "$FAKE_VISIBILITY" ;;
  "repo view someone/testers --json url -q .url") echo "https://github.com/someone/testers" ;;
  "api graphql "*)
    if [ -n "$LOCAL_GIT" ]; then
      expression=${10#expression=}
      "$LOCAL_GIT" --git-dir="$FAKE_REMOTE" rev-parse --verify -q "$expression" || true
    else
      echo offline-blob
    fi ;;
  "secret list -R someone/testers --json name -q .[].name")
    [ "$FAIL_SETUP" != list ] || exit 1
    echo "$EXISTING_SECRETS"
    for name in ARTIFACT_PASSPHRASE OPENAI_API_KEY CLAUDE_CODE_OAUTH_TOKEN ANTHROPIC_API_KEY; do
      if [ -f "$FAKE_SECRETS/$name" ]; then echo "$name"; fi
    done ;;
  "secret set "*" -R someone/testers")
    [ "$FAIL_SETUP" != "$3" ] || exit 1
    cat > "$FAKE_SECRETS/$3" ;;
  *) echo "unexpected gh call: $*" >&2; exit 1 ;;
esac
"""
FAKE_GIT = """#!/usr/bin/env bash
echo "$*" >> "$FAKE_SECRETS/git-args"
if [ "$FAIL_SETUP" = push ] && [ "$3" = push ]; then exit 1; fi
if [ -n "$LOCAL_GIT" ]; then exec "$LOCAL_GIT" "$@"; fi
case "$*" in
  "symbolic-ref --quiet --short HEAD") echo main ;;
  "rev-parse HEAD:results_public.pem") echo offline-blob ;;
esac
"""   # otherwise the public key is already committed
# Anthropic answers 401 to a key containing "bad", 200 otherwise; logs its arguments
FAKE_CURL = """#!/usr/bin/env bash
echo "$*" >> "$FAKE_SECRETS/curl-args"
if grep -q bad; then printf 401; else printf 200; fi
"""


class SetupTests:
    @classmethod
    def setUpClass(cls):
        home = tempfile.TemporaryDirectory()
        cls.addClassCleanup(home.cleanup)
        cls.home = Path(home.name)
        keys = cls.home / ".mobile-agent-testers"
        keys.mkdir()
        subprocess.run(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048",
                        "-out", str(keys / "someone_testers.pem")], check=True, capture_output=True)

    def run_setup(self, answers, visibility="PUBLIC", existing="ARTIFACT_PASSPHRASE",
                  fresh=False, fail="", public_key=None, branch="main"):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        work = Path(temp.name) / "repo"
        work.mkdir()
        bin_dir, secrets = work.parent / "bin", work.parent / "secrets"
        bin_dir.mkdir()
        secrets.mkdir()
        for name, body in (("gh", FAKE_GH), ("git", FAKE_GIT), ("curl", FAKE_CURL)):
            (bin_dir / name).write_text(body)
            (bin_dir / name).chmod(0o755)
        shutil.copy(ROOT / self.script, work)
        env = {"PATH": f"{bin_dir}:{os.environ['PATH']}", "HOME": str(self.home),
               "FAKE_SECRETS": str(secrets), "FAKE_VISIBILITY": visibility,
               "EXISTING_SECRETS": existing, "FAIL_SETUP": fail}
        if fresh:
            self.remote = self.prepare_local_remote(work, env, branch)
        if public_key is not None:
            env["HOME"] = temp.name
            (work / "results_public.pem").write_bytes(public_key)
        self.work = work
        self.env = env
        return self.invoke_setup(answers), secrets

    def invoke_setup(self, answers):
        return subprocess.run(self.command, cwd=self.work, input=answers, capture_output=True,
                              text=True, env=self.env, timeout=30)

    @staticmethod
    def prepare_local_remote(work, env, branch):
        """Inspect the real setup commit without allowing Git to use the network."""
        remote = work.parent / "remote.git"
        env.update(LOCAL_GIT=shutil.which("git"), GIT_ALLOW_PROTOCOL="file", HOME=str(work.parent),
                   FAKE_REMOTE=str(remote),
                   GIT_AUTHOR_NAME="Tester", GIT_AUTHOR_EMAIL="tester@example.org",
                   GIT_COMMITTER_NAME="Tester", GIT_COMMITTER_EMAIL="tester@example.org")

        def git(*args):
            subprocess.run(["git", *args], cwd=work, env=env, check=True, capture_output=True)

        git("init", "-q", "--bare", "-b", "main", remote)
        git("init", "-q", "-b", branch)
        # Route the selected repository to the stand-in even if Git's default
        # push remote points somewhere else.
        git("remote", "add", "origin", "https://github.com/elsewhere/wrong-repo")
        git("config", f"url.{remote}.insteadOf", "https://github.com/someone/testers")
        (work / "unrelated.env").write_text("previously staged local data")
        git("add", "unrelated.env")
        return remote

    def assert_codex_instructions(self, output):
        self.assertRegex(output, r"gh workflow run agent-testers\.yml -R someone/testers --ref '?main'? -f model=codex\n")
        self.assertNotRegex(output, r"gh workflow run agent-testers\.yml -R someone/testers --ref '?main'?\n")

    def assert_secret_private(self, key, proc, secrets):
        self.assertNotIn(key, proc.stdout + proc.stderr)
        for path in list(secrets.glob("*-args")) + list(self.work.rglob("*")):
            if path.is_file():
                self.assertNotIn(key.encode(), path.read_bytes(), str(path))

    def test_openai_only_setup_keeps_the_key_private_and_selects_codex(self):
        key = "sk-proj-offline-setup-sentinel"
        proc, secrets = self.run_setup(f"3\n\n  {key}  \n", existing="")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual((secrets / "OPENAI_API_KEY").read_text().rstrip("\n"), key)
        self.assertRegex((secrets / "ARTIFACT_PASSPHRASE").read_text(), r"^[a-f0-9]{64}$")
        self.assertIn("BEGIN PUBLIC KEY", (self.work / "results_public.pem").read_text())
        self.assertFalse((secrets / "curl-args").exists())
        self.assert_secret_private(key, proc, secrets)
        self.assert_codex_instructions(proc.stdout)

    def test_existing_openai_secret_skips_the_prompt_and_preserves_results_setup(self):
        private = self.home / ".mobile-agent-testers" / "someone_testers.pem"
        before = private.read_bytes()
        proc, secrets = self.run_setup("", existing="OPENAI_API_KEY\nARTIFACT_PASSPHRASE")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertNotIn("secret set", (secrets / "gh-args").read_text())
        self.assertEqual(private.read_bytes(), before)
        self.assertIn("OPENAI_API_KEY", proc.stdout)
        self.assert_codex_instructions(proc.stdout)

    def test_existing_claude_fork_gets_the_direct_openai_command(self):
        proc, secrets = self.run_setup("", existing="ARTIFACT_PASSPHRASE\nANTHROPIC_API_KEY")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertNotIn("secret set", (secrets / "gh-args").read_text())
        self.assertIn("gh secret set OPENAI_API_KEY -R someone/testers", proc.stdout)
        self.assertRegex(proc.stdout, r"gh workflow run agent-testers\.yml -R someone/testers --ref '?main'?\n")

    def test_mixed_credentials_keep_the_claude_demo(self):
        for claude in ("ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN"):
            with self.subTest(credential=claude):
                proc, secrets = self.run_setup("", existing=f"ARTIFACT_PASSPHRASE\nOPENAI_API_KEY\n{claude}")
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                self.assertNotIn("secret set", (secrets / "gh-args").read_text())
                self.assertRegex(proc.stdout, r"gh workflow run agent-testers\.yml -R someone/testers --ref '?main'?\n")
                self.assertNotIn("model=codex", proc.stdout)

    def test_another_machine_preserves_the_forks_public_key(self):
        private = self.home / ".mobile-agent-testers" / "someone_testers.pem"
        public = subprocess.check_output(["openssl", "pkey", "-in", private, "-pubout"])
        proc, secrets = self.run_setup("", existing="ARTIFACT_PASSPHRASE\nCLAUDE_CODE_OAUTH_TOKEN",
                                       public_key=public)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual((self.work / "results_public.pem").read_bytes(), public)
        self.assertFalse((self.work.parent / ".mobile-agent-testers" / private.name).exists())
        self.assertNotIn("secret set", (secrets / "gh-args").read_text())
        self.assertIn("gh secret set OPENAI_API_KEY -R someone/testers", proc.stdout)

    def test_preconfigured_secrets_still_replace_the_shipped_template_key(self):
        template = TEMPLATE_KEY.read_bytes().replace(b"\r", b"")
        # Keep this fixture tied to the key the workflow rejects.
        workflow = (ROOT / ".github/workflows/agent-testers.yml").read_text(encoding="utf-8")
        self.assertIn(hashlib.sha256(template).hexdigest(), workflow)
        proc, _ = self.run_setup("", existing="ARTIFACT_PASSPHRASE\nOPENAI_API_KEY",
                                 public_key=template.replace(b"\n", b"\r\n"))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertNotEqual((self.work / "results_public.pem").read_bytes().replace(b"\r", b""), template)
        self.assertTrue((self.work.parent / ".mobile-agent-testers" / "someone_testers.pem").is_file())
        self.assert_codex_instructions(proc.stdout)

    def test_failed_secret_lookup_leaves_secrets_and_results_key_untouched(self):
        template = TEMPLATE_KEY.read_bytes()
        proc, secrets = self.run_setup("", existing="", fail="list", public_key=template)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("Could not list secrets for someone/testers", proc.stderr)
        self.assertNotIn("secret set", (secrets / "gh-args").read_text())
        self.assertFalse((secrets / "git-args").exists())
        self.assertFalse((self.work.parent / ".mobile-agent-testers").exists())
        self.assertEqual((self.work / "results_public.pem").read_bytes(), template)

    def test_rejected_openai_secret_stops_before_commit_or_demo(self):
        key = "sk-proj-rejected-sentinel"
        proc, secrets = self.run_setup(f"3\n{key}\n", existing="", fail="OPENAI_API_KEY")
        self.assertNotEqual(proc.returncode, 0)
        self.assert_secret_private(key, proc, secrets)
        self.assertIn("Could not set OPENAI_API_KEY on someone/testers", proc.stderr)
        self.assertNotIn("gh workflow run", proc.stdout)
        self.assertFalse((secrets / "ARTIFACT_PASSPHRASE").exists())
        self.assertFalse((secrets / "git-args").exists())

    def test_failed_passphrase_write_resumes_with_the_saved_openai_credential(self):
        key = "sk-proj-offline-retry"
        proc, secrets = self.run_setup(f"3\n{key}\n", existing="", fail="ARTIFACT_PASSPHRASE")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("Could not set ARTIFACT_PASSPHRASE on someone/testers", proc.stderr)
        self.assertNotIn("gh workflow run", proc.stdout)
        self.assertFalse((self.work / "results_public.pem").exists())
        self.assert_secret_private(key, proc, secrets)

        self.env["FAIL_SETUP"] = ""
        (secrets / "gh-args").unlink()
        proc = self.invoke_setup("")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assert_codex_instructions(proc.stdout)
        self.assertNotIn("secret set OPENAI_API_KEY", (secrets / "gh-args").read_text())
        self.assertTrue((secrets / "ARTIFACT_PASSPHRASE").exists())
        self.assert_secret_private(key, proc, secrets)

    def test_fresh_setup_pushes_only_the_results_public_key_and_can_repeat(self):
        key = "sk-proj-offline"
        proc, secrets = self.run_setup(f"3\n{key}\n", existing="", fresh=True)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        files = subprocess.check_output(["git", "ls-tree", "-r", "--name-only", "HEAD"],
                                        cwd=self.remote, text=True)
        self.assertEqual(files.splitlines(), ["results_public.pem"])
        public = subprocess.check_output(["git", "show", "HEAD:results_public.pem"], cwd=self.remote)
        private = self.work.parent / ".mobile-agent-testers" / "someone_testers.pem"
        self.assertEqual(public, subprocess.check_output(["openssl", "pkey", "-in", private, "-pubout"]))
        before = private.read_bytes()
        commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=self.remote)
        passphrase = (secrets / "ARTIFACT_PASSPHRASE").read_bytes()
        self.assert_secret_private(key, proc, secrets)
        self.assert_secret_private(passphrase.decode().strip(), proc, secrets)

        (secrets / "gh-args").unlink()
        self.env["FAIL_SETUP"] = "push"
        proc = self.invoke_setup("")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assert_codex_instructions(proc.stdout)
        self.assertNotIn("secret set", (secrets / "gh-args").read_text())
        self.assertEqual((secrets / "ARTIFACT_PASSPHRASE").read_bytes(), passphrase)
        self.assertEqual(private.read_bytes(), before)
        self.assertEqual((self.work / "results_public.pem").read_bytes(), public)
        self.assertEqual(subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=self.remote), commit)

    def test_failed_key_push_retries_and_suggests_the_published_branch(self):
        proc, secrets = self.run_setup("3\nsk-proj-offline-retry-push\n", existing="", fresh=True,
                                       fail="push", branch="setup-preview")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("Could not push the results public key", proc.stderr)
        self.assertNotIn("gh workflow run", proc.stdout)
        commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=self.work)

        self.env["FAIL_SETUP"] = ""
        (secrets / "gh-args").unlink()
        proc = self.invoke_setup("")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        pushed = subprocess.run(["git", "rev-parse", "--verify", "refs/heads/setup-preview"],
                                cwd=self.remote, capture_output=True)
        self.assertEqual(pushed.returncode, 0)
        self.assertEqual(pushed.stdout, commit)
        self.assertNotIn("secret set", (secrets / "gh-args").read_text())
        self.assertRegex(proc.stdout, r"gh workflow run .* --ref '?setup-preview'? -f model=codex\n")

    def test_subscription_token_after_a_wrong_choice_and_an_empty_paste(self):
        proc, secrets = self.run_setup("5\n1\n\n  sk-ant-oat01-abc \n")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual((secrets / "CLAUDE_CODE_OAUTH_TOKEN").read_text().rstrip("\n"), "sk-ant-oat01-abc")
        self.assert_secret_private("sk-ant-oat01-abc", proc, secrets)
        self.assertIn("Nothing pasted", proc.stdout)
        self.assertNotIn("Warning", proc.stdout)
        self.assertFalse((secrets / "curl-args").exists())   # tokens are not checked online
        self.assertIn("about 20 min", proc.stdout)
        self.assertIn("gh run watch", proc.stdout)


class SetupBash(SetupTests, unittest.TestCase):
    script = "setup.sh"
    command = ["bash", script]

    def test_api_key_refused_then_accepted_never_on_the_command_line(self):
        proc, secrets = self.run_setup("2\nsk-ant-api03-bad\nsk-ant-api03-good\n")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual((secrets / "ANTHROPIC_API_KEY").read_text(), "sk-ant-api03-good")
        self.assertIn("Anthropic refused this key (401)", proc.stdout)
        self.assertIn("Key checked with Anthropic", proc.stdout)
        self.assertNotIn("sk-ant", (secrets / "curl-args").read_text())

    def test_warns_about_an_unexpected_prefix_and_a_private_repo(self):
        proc, secrets = self.run_setup("1\nsomething-else\n", visibility="PRIVATE")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("does not start with sk-ant-oat", proc.stdout)
        self.assertIn("someone/testers is private", proc.stdout)
        self.assertEqual((secrets / "CLAUDE_CODE_OAUTH_TOKEN").read_text(), "something-else")


@unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 is required to run setup.ps1")
class SetupPowerShell(SetupTests, unittest.TestCase):
    script = "setup.ps1"
    # Read-Host -AsSecureString needs a terminal. Simulate its hidden input,
    # echoing ordinary answers so a missing -AsSecureString leaks the sentinel.
    command = ["pwsh", "-NoProfile", "-NonInteractive", "-Command", """
        function Read-Host($Prompt, [switch]$AsSecureString) {
            $answer = [Console]::ReadLine()
            if ($null -eq $answer) { throw "Unexpected prompt: $Prompt" }
            if (-not $AsSecureString) { Write-Host $answer; return $answer }
            if (!$answer) { return [Security.SecureString]::new() }
            ConvertTo-SecureString $answer -AsPlainText -Force
        }
        & ./setup.ps1
        exit $LASTEXITCODE
    """]

    def test_anthropic_api_key_still_configures_claude(self):
        proc, secrets = self.run_setup("2\nsk-ant-api03-good\n")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual((secrets / "ANTHROPIC_API_KEY").read_text().rstrip("\n"), "sk-ant-api03-good")
        self.assert_secret_private("sk-ant-api03-good", proc, secrets)
        self.assertRegex(proc.stdout, r"gh workflow run agent-testers\.yml -R someone/testers --ref '?main'?\n")


class PowerShellSource(unittest.TestCase):
    def setUp(self):
        self.script = (ROOT / "setup.ps1").read_text(encoding="utf-8")
        self.code_lines = [
            line.split("#", 1)[0].strip()
            for line in self.script.splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]

    def test_gh_secret_set_uses_stdin_never_command_line_body(self):
        secret_calls = [line for line in self.code_lines
                        if not line.startswith("Write-Host ") and re.search(r"\bgh\s+secret\s+set\b", line)]
        self.assertGreaterEqual(len(secret_calls), 2)
        targets = set()
        for line in secret_calls:
            self.assertIsNone(
                re.search(r"(?:^|\s)(?:--body|-b)(?:\s|=|$)", line),
                f"setup.ps1 passes a secret on gh's command line: {line}",
            )
            match = re.search(r"\|\s*gh\s+secret\s+set\s+(ARTIFACT_PASSPHRASE|\$name)\s+-R\s+\$repo$", line)
            self.assertIsNotNone(match, f"expected secret to be piped on stdin to gh secret set: {line}")
            targets.add(match.group(1))
        self.assertEqual(targets, {"ARTIFACT_PASSPHRASE", "$name"})

    def test_clears_plaintext_secret_variables_and_bstr(self):
        self.assertIn("Remove-Variable passphrase", self.script)
        self.assertIn("Remove-Variable plain", self.script)
        self.assertIn("ZeroFreeBSTR", self.script)


if __name__ == "__main__":
    unittest.main()
