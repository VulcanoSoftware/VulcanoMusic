#!/usr/bin/env bash
# Puts the whole site together in a folder: the setup page from this checkout, plus a preview for every open
# pull request at /preview/pr-<number>/. Closed pull requests disappear by themselves.
#   build-site.sh <folder>
# Needs GH_TOKEN and GITHUB_REPOSITORY.
set -euo pipefail
site=$1
mkdir -p "$site"
cp -R docs/. "$site/"

# Only branches of this repository: a fork must not be able to publish on our address.
gh api --paginate "repos/$GITHUB_REPOSITORY/pulls?state=open&per_page=100" --jq '.[]
  | select(.head.repo.full_name == .base.repo.full_name and .user.login != "dependabot[bot]")
  | "\(.number) \(.head.sha)"' > pulls.txt

while read -r number commit; do
  folder=$site/preview/pr-$number
  mkdir -p "$folder"
  if git fetch --quiet --depth=1 origin "$commit" && git archive "$commit:docs" | tar -x -C "$folder"; then
    echo "$commit" > "$folder/commit.txt"
    echo "Pull request $number: $commit"
  else
    rm -rf "$folder"
    echo "::warning::No preview for pull request $number."
  fi
done < pulls.txt
rm pulls.txt
# Only real files: a link could point outside the site.
find "$site" -type l -delete
