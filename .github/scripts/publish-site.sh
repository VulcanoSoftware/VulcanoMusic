#!/usr/bin/env bash
# Publishes the setup page to the gh-pages branch.
#   publish-site.sh main          docs/ becomes the site itself
#   publish-site.sh preview 4     docs/ becomes /preview/pr-4/
#   publish-site.sh remove 4      removes /preview/pr-4/
# Run it in a checkout that may push.
set -euo pipefail
action=$1 number=${2:-}
[[ $action == main || $number =~ ^[0-9]+$ ]] || { echo "Give a pull request number."; exit 1; }
source=$(pwd)
commit=$(git rev-parse HEAD)
site=$(mktemp -d)/site
folder=preview/pr-$number

git config user.name 'github-actions[bot]'
git config user.email '41898282+github-actions[bot]@users.noreply.github.com'

# Another pull request may publish at the same moment, so start again from the newest state if a push is refused.
for attempt in 1 2 3 4 5; do
  if [ -n "$(git ls-remote --heads origin gh-pages)" ]; then
    git fetch --quiet --depth=1 origin gh-pages
    git worktree add --quiet --force --detach "$site" FETCH_HEAD
  elif [ "$action" = remove ]; then
    exit 0
  else
    git worktree add --quiet --orphan -b gh-pages-new "$site"
  fi

  cd "$site"
  # A first preview may not leave the site itself empty.
  if [ "$action" = preview ] && [ ! -f index.html ]; then
    git -C "$source" fetch --quiet --depth=1 origin main
    git -C "$source" archive FETCH_HEAD:docs | tar -x
  fi
  case $action in
    main)
      find . -mindepth 1 -maxdepth 1 ! -name .git ! -name preview -exec rm -rf {} +
      cp -R "$source/docs/." . ;;
    preview)
      rm -rf "$folder"
      mkdir -p "$folder"
      cp -R "$source/docs/." "$folder/"
      echo "$commit" > "$folder/commit.txt" ;;
    remove)
      rm -rf "$folder" ;;
  esac
  touch .nojekyll
  git add --all --force
  if git diff --cached --quiet; then echo "Nothing changed."; exit 0; fi
  git commit --quiet -m "Publish ${action} ${number:+pull request $number }(${commit::7})"
  if git push --quiet origin HEAD:refs/heads/gh-pages; then echo "Published."; exit 0; fi

  cd "$source"
  git worktree remove --force "$site"
  git branch --quiet -D gh-pages-new 2>/dev/null || true
  sleep $((attempt * 3))
done
echo "::error::Could not publish the setup page."
exit 1
