import { DevicesPage } from './pages/devices/DevicesPage';
import { useSettings } from './hooks/useSettings';
import { useStrings } from './hooks/useStrings';
import { ExperimentalBanner } from './shared/ExperimentalBanner';

/**
 * Root component for the spike: a single page, the Devices table (no router
 * - epic decision 2). Gated by UI_ENABLE_NEWUI (story 03's rollout-toggle
 * PRD): off shows a plain disabled message instead of the table, even when
 * reached by direct URL - that's the whole point of the toggle, since typing
 * the URL is the only way this page is reached at all (story 02's own
 * Non-goals). The gate and the experimental banner are one mechanism, not
 * two independently toggleable ones (PRD's Final check).
 *
 * `<DevicesPage>` is mounted only once `enableNewUi` is known to be
 * explicitly `true` - never during the settings-loading window, even
 * briefly. An earlier version rendered it by default while settings were
 * still loading (on the reasoning that `DevicesPage`'s own query is
 * separately gated on the token), which let its `useDevices()` query
 * become briefly enabled before this gate caught up and unmounted it -
 * a real, reproducible extra `/server/graphql` request on every load with
 * the toggle off, caught by a live Playwright test that asserts zero
 * requests in that case. Rendering nothing while settings are still
 * loading (rather than defaulting to either branch) also avoids a flash
 * of the disabled message on an enabled instance while settings resolve.
 *
 * `settingsQuery.isError` is checked separately from "still loading" -
 * both leave `settingsQuery.data` undefined, but they are not the same
 * state. The most common real cause is a password-protected instance:
 * useSettings()'s fetch hits security.php's session gate and either
 * follows a redirect to the login page's HTML (failing res.json() with a
 * SyntaxError) or gets a non-2xx status (useSettings.ts's own res.ok
 * check). Either way, showing sign-in guidance here - not a silent blank
 * page, and not mounting <DevicesPage> on defaulted/absent settings - is
 * what the user actually needs to do next. This message is a plain
 * literal, not run through str(): useStrings() itself depends on
 * settingsQuery.data?.uiLang, which is unavailable in this exact branch.
 */
export function App() {
  const settingsQuery = useSettings();
  const stringsQuery = useStrings(settingsQuery.data?.uiLang);
  const str = stringsQuery.data?.str ?? ((key: string) => key);

  if (settingsQuery.isError) {
    return (
      <main>
        <p>Could not load settings. If this instance requires a password, sign in to the main UI first, then reload this page.</p>
      </main>
    );
  }

  if (!settingsQuery.data) {
    return null;
  }

  if (!settingsQuery.data.enableNewUi) {
    return (
      <main>
        <p>{str('NewUI_Disabled')}</p>
      </main>
    );
  }

  return (
    // AdminLTE's own `.content` class (app.css chain, loaded in index.html) -
    // its 15px padding is what Bootstrap's `.row` (Tiles.tsx's #TileCards)
    // expects to cancel its own -15px margins against; legacy always nests
    // `.row` inside `<section class="content">` for exactly this reason.
    // Without it, `.row`'s negative margins have nothing to compensate and
    // push the whole page 15px wider than the viewport.
    <main className="content">
      <ExperimentalBanner strings={stringsQuery.data} />
      <h1>{str('Device_Shortcut_Devices')}</h1>
      <DevicesPage />
    </main>
  );
}
