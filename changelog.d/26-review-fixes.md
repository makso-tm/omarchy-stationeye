### Fixed
- When the NAS stops listing events while cameras keep working, the panel says that
  motion alerts are not coming, also before any event has been read, and the bar
  tooltip adds "no motion alerts", also during a motion alert, until events work
  again (#26).
- Closing the connect form drops its unsaved edits: opening it again shows the
  saved settings and checks the saved address right away. Until the saved
  settings arrive, also while the daemon restarts, the form waits instead of taking
  input that would be lost (#27).
- A recording whose download ends early is not played: the panel shows the error
  and nothing partial is left on disk (#28).
