import { boxApi } from "./api";
import { localServerApi, localServerBase } from "../../shared/localServer";
import { apiBackendBase, apiBoxOAuthCallbackPath, boxOAuthRedirectUri } from "../../shared/runtimeConfig";

// Shared by Build Source and Daily Report; uses the tool's existing Box app,
// callback and backend token storage.
export async function startBoxAuthorization() {
  if (boxOAuthRedirectUri === `${localServerBase}/box/oauth/callback`) {
    await localServerApi.setSetting("box.oauth.backend_base", apiBackendBase);
    await localServerApi.setSetting("box.oauth.callback_path", apiBoxOAuthCallbackPath);
  }
  return boxApi.startOAuth({ redirect_uri: boxOAuthRedirectUri });
}
