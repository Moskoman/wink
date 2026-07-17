"""
wink/ui/onboarding/

First-run setup, built inside the shared app shell (see MainWindow's
root stack) so the hand-off to the main tab is seamless. See
ONBOARDING_ROADMAP.md for the full plan.

  flow.py   -- OnboardingFlow: the inner stack of steps + Back/Next/
               progress chrome + step-to-step transitions.
  step.py   -- OnboardingStep: base class every step subclasses.
  steps/    -- the individual step screens (Welcome, Anki, ...).
"""
