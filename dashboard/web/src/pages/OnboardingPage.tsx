import { en } from "../i18n/en";
import { AppShell } from "../layout/AppShell";

export function OnboardingPage({ onContinue }: { onContinue: () => void }) {
  return (
    <AppShell title={en.onboarding.title}>
      <ol style={{ margin: 0, paddingLeft: 20, display: "grid", gap: 12 }}>
        <li>{en.onboarding.step1}</li>
        <li>{en.onboarding.step2}</li>
      </ol>
      <div>
        <button type="button" className="btn btn-primary" onClick={onContinue}>
          {en.onboarding.continue}
        </button>
      </div>
    </AppShell>
  );
}
