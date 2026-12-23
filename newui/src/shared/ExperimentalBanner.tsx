import type { Strings } from '../hooks/useStrings';

/**
 * Persistent banner shown whenever the new UI is reachable at all (story 03's
 * rollout-toggle PRD) - not independently dismissible or gated beyond the
 * toggle itself (see the PRD's Rejected alternatives). Shared, not
 * page-scoped, since every future page behind the same toggle needs it.
 * @param strings - the resolved strings from `useStrings()`, or undefined while loading.
 */
export function ExperimentalBanner({ strings }: { strings: Strings | undefined }) {
  const str = strings?.str ?? ((key: string) => key);
  return <p className="newui-experimental-banner">{str('NewUI_ExperimentalBanner')}</p>;
}
