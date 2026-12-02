const TOKEN_USAGE_UPDATED_EVENT = "token-usage-updated"

async function getUsage() {
  const response = await fetch('/api/general/v0/user_token', {
    method: 'GET',
    credentials: 'same-origin'
  })

  // TODO: handle errors
  return await response.json()
}

function notifyTokenUsageUpdated() {
  window.dispatchEvent(new Event(TOKEN_USAGE_UPDATED_EVENT))
}

export { getUsage, notifyTokenUsageUpdated, TOKEN_USAGE_UPDATED_EVENT }