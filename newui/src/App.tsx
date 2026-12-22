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
 */
export function App() {
  const settingsQuery = useSettings();
  const stringsQuery = useStrings(settingsQuery.data?.uiLang);
  const str = stringsQuery.data?.str ?? ((key: string) => key);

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
    <main>
      <ExperimentalBanner strings={stringsQuery.data} />
      <h1>Devices</h1>
      <DevicesPage />
    </main>
  );
}
