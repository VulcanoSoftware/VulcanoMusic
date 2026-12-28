#!/usr/bin/env bash
# Writes the comment for testers on a pull request. There is one comment, which every commit updates.
#   preview-comment.sh ready | removed
# Needs GH_TOKEN, GITHUB_REPOSITORY, NUMBER, COMMIT; and for "ready" IMAGE_RESULT, SITE_RESULT and SITE_STARTED.
set -euo pipefail
marker='<!-- vulcanomusic-preview -->'
repo=$GITHUB_REPOSITORY owner=${GITHUB_REPOSITORY%/*} name=${GITHUB_REPOSITORY#*/}
image=ghcr.io/${repo,,} tag=preview-pr-$NUMBER
page=https://${owner,,}.github.io/$name/preview/pr-$NUMBER/
run=${GITHUB_SERVER_URL:-https://github.com}/$repo/actions/runs/${GITHUB_RUN_ID:-}

# Can someone without an account download the image?
image_is_public() {
  local token
  token=$(curl -fsS "https://ghcr.io/token?scope=repository:${repo,,}:pull" | jq -r .token) &&
    curl -fsS -o /dev/null -H "Authorization: Bearer $token" \
      -H 'Accept: application/vnd.oci.image.index.v1+json, application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json' \
      "https://ghcr.io/v2/${repo,,}/manifests/$tag"
}

page_is_live() {
  for _ in $(seq "${PAGE_TRIES:-40}"); do
    [ "$(curl -fsS "${page}commit.txt?$RANDOM" 2>/dev/null)" = "$COMMIT" ] && return 0
    sleep 6
  done
  return 1
}

if [ "$1" = removed ]; then
  body="$marker
## Preview removed

This pull request is closed, so its preview image and setup page are gone. The newest version is on the [setup page](https://${owner,,}.github.io/$name/)."
else
  notes=
  if [ "$IMAGE_RESULT" != success ]; then
    image_status="❌ [Build failed]($run)"
  elif image_is_public; then
    image_status='✅ Ready'
  else
    image_status='🔒 Not public yet'
    notes+="
> [!IMPORTANT]
> **For the owner:** testers cannot download the image until it is public. Open the [package](https://github.com/$repo/pkgs/container/${name,,}), then **Package settings > Change visibility > Public**. You do this once.
"
  fi
  build=$(gh api "repos/$repo/pages" --jq .build_type 2>/dev/null || true)
  if [ "$SITE_RESULT" != success ]; then
    page_status="❌ [Publishing failed]($run)"
  elif [ "$SITE_STARTED" != true ]; then
    page_status='⚙️ Not available yet'
    notes+="
> [!NOTE]
> There is no preview page yet, because the workflow that publishes it is not on the main branch. The Docker image can be tested.
"
  elif [ "$build" != workflow ]; then
    page_status='⚙️ Not online yet'
    notes+="
> [!IMPORTANT]
> **For the owner:** open [Settings > Pages](https://github.com/$repo/settings/pages) and set **Source** to **GitHub Actions**. Then run the checks of this pull request again. You do this once.
"
  elif page_is_live; then
    page_status='✅ Ready'
  else
    page_status='⏳ Online in a few minutes'
  fi

  body="$marker
## 🧪 Test this pull request

| | Status | Link |
|---|---|---|
| **Setup page** | $page_status | **[Open the preview]($page)** |
| **Docker image** | $image_status | \`$image:$tag\` |

Built from commit $COMMIT. Every new commit updates both.
$notes
### How to test

1. Open the [preview of the setup page]($page) and follow the steps.
2. Use a **separate test bot**. With the token of a bot that is already running, both would answer.
3. Start the download. It installs the version from this pull request in its own folder, with the control panel on port 8081. A bot you already run is not touched.
4. Did you find a problem? Write a comment here with what you did and what happened.

<details>
<summary>Only the Docker image</summary>

In a folder with the bot's \`docker-compose.yml\`, add this line to \`.env\`:

\`\`\`
VULCANOMUSIC_IMAGE=$image:$tag
\`\`\`

Then run:

\`\`\`bash
docker compose pull
docker compose up -d
\`\`\`

To stay on exactly this commit, use the tag \`$tag-${COMMIT::7}\`. Preview images are for PCs and Macs with Docker Desktop, not for a Raspberry Pi.

</details>"
fi

id=$(gh api --paginate "repos/$repo/issues/$NUMBER/comments?per_page=100" \
  --jq ".[] | select(.user.login == \"github-actions[bot]\" and (.body | startswith(\"$marker\"))) | .id" | head -1)
if [ -n "$id" ]; then
  gh api -X PATCH "repos/$repo/issues/comments/$id" -f body="$body" --jq .html_url
elif [ "$1" = ready ]; then
  gh api "repos/$repo/issues/$NUMBER/comments" -f body="$body" --jq .html_url
fi
