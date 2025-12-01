import os
import subprocess
import tempfile
import shutil
from pathlib import Path
from github.GithubException import GithubException

from github_wrapper import GithubWrapper


# ------------------------------------------------------------
# Helpers
# ------------------------------------------------------------

def clone_repo(url, dest):
    subprocess.run(["git", "clone", url, dest], check=True)


def extract_repo_name(url):
    return url.rstrip("/").split("/")[-1]


def sync_files(template_path, repo_path):
    for root, dirs, files in os.walk(template_path):
        # skip the template's .git directory entirely
        dirs[:] = [d for d in dirs if d != ".git"]

        rel = os.path.relpath(root, template_path)
        target_dir = os.path.join(repo_path, rel)
        os.makedirs(target_dir, exist_ok=True)

        for file in files:
            # do NOT skip dotfiles
            src = os.path.join(root, file)
            dst = os.path.join(target_dir, file)

            shutil.copy2(src, dst)  # force overwrite even if exists



def commit_and_push(repo_path, branch_name):
    subprocess.run(["git", "-C", repo_path, "checkout", "-b", branch_name], check=True)
    subprocess.run(["git", "-C", repo_path, "add", "-A"], check=True)

    status = subprocess.check_output(["git", "-C", repo_path, "status", "--porcelain"])
    if not status.strip():
        return False

    subprocess.run(["git", "-C", repo_path, "commit", "-m", "Template sync"], check=True)
    subprocess.run(["git", "-C", repo_path, "push", "origin", branch_name], check=True)
    return True


def enable_auto_merge(gh, pr):
    q = """
    mutation($prId: ID!) {
      enablePullRequestAutoMerge(
        pullRequestId: $prId
        mergeMethod: SQUASH
      ) {
        clientMutationId
      }
    }
    """
    try:
        gh.get_graphql_client().execute(q, {"prId": pr.node_id})
        return True
    except Exception:
        return False


def try_direct_merge(pr):
    try:
        pr.merge(merge_method="squash")
        return True
    except Exception:
        return False


def get_inherited_repos(org, template_repo):
    inherited = []
    for repo in org.get_repos():
        if repo.template_repository and repo.template_repository.id == template_repo.id:
            inherited.append(repo)
    return inherited


def read_from_txt(path, org):
    repos = []
    with open(path, "r") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            name = extract_repo_name(line)
            try:
                repos.append(org.get_repo(name))
            except Exception:
                pass
    return repos


# ------------------------------------------------------------
# Main
# ------------------------------------------------------------

def sync(template_repo_url, txt_path="repos.txt"):
    gh = GithubWrapper.get_github()
    org = GithubWrapper.get_github_org()

    template_name = extract_repo_name(template_repo_url)
    template_repo = org.get_repo(template_name)

    # mode: text file if exists
    txt_exists = os.path.exists(txt_path)

    if txt_exists:
        targets = read_from_txt(txt_path, org)
        print(f"Loaded {len(targets)} repos from {txt_path}")
    else:
        targets = get_inherited_repos(org, template_repo)
        print(f"Auto-detected {len(targets)} inherited repos")

    with tempfile.TemporaryDirectory() as tmpdir:
        template_path = Path(tmpdir) / "template"
        clone_repo(template_repo.clone_url, str(template_path))

        for repo in targets:
            print("Syncing", repo.name)

            with tempfile.TemporaryDirectory() as rtmp:
                repo_path = Path(rtmp) / repo.name
                clone_repo(repo.clone_url, str(repo_path))

                sync_files(str(template_path), str(repo_path))

                branch = "template-sync"

                changed = commit_and_push(str(repo_path), branch)
                if not changed:
                    print("No changes → skip", repo.name)
                    continue

                try:
                    pr = repo.create_pull(
                        title="Sync from template",
                        body="Automated sync",
                        head=branch,
                        base=repo.default_branch,
                    )
                except GithubException as e:
                    print("PR failed", repo.name, e)
                    continue

                if enable_auto_merge(gh, pr):
                    print("Auto-merge enabled", repo.name)
                    continue

                if try_direct_merge(pr):
                    print("Direct merge OK", repo.name)
                else:
                    print("Merge blocked", repo.name)


if __name__ == "__main__":
    sync("https://github.com/100-Devs-1-Game/MinimalProjectTemplate")
