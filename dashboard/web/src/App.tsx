import { useMemo, useState } from "react";
import { Navigate, Route, Routes } from "react-router-dom";
import { NewTaskWizard } from "./components/NewTaskWizard";
import { AccountsPage } from "./pages/AccountsPage";
import { ActivityPage } from "./pages/ActivityPage";
import { CalendarPage } from "./pages/CalendarPage";
import { OnboardingPage } from "./pages/OnboardingPage";
import { QueuePage } from "./pages/QueuePage";
import { SettingsPage } from "./pages/SettingsPage";
import { TodayPage } from "./pages/TodayPage";

export default function App() {
  const [wizardOpen, setWizardOpen] = useState(false);
  const [onboarded, setOnboarded] = useState(() => {
    return localStorage.getItem("folio.onboarded") === "1";
  });
  const defaultAccount = useMemo(
    () => localStorage.getItem("folio.defaultAccount") || "deve",
    [],
  );

  if (!onboarded) {
    return (
      <OnboardingPage
        onContinue={() => {
          localStorage.setItem("folio.onboarded", "1");
          setOnboarded(true);
        }}
      />
    );
  }

  return (
    <>
      <Routes>
        <Route path="/" element={<TodayPage onNewTask={() => setWizardOpen(true)} />} />
        <Route path="/queue" element={<QueuePage onNewTask={() => setWizardOpen(true)} />} />
        <Route path="/calendar" element={<CalendarPage />} />
        <Route path="/accounts" element={<AccountsPage />} />
        <Route path="/activity" element={<ActivityPage />} />
        <Route path="/settings" element={<SettingsPage />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
      <NewTaskWizard
        open={wizardOpen}
        onClose={() => setWizardOpen(false)}
        defaultAccount={defaultAccount}
      />
    </>
  );
}
