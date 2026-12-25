### Fixed
- Edge cases at extreme sizes: running recordings no longer count against the history of finished events, so a finished event the panel offers stays playable; an alert of a camera new to the list waits until the panel has sent the mutes for that list, so a camera muted beyond the 1000 ids sent stays quiet when it returns; and the panel deduplicates saved mutes in linear time (#56).
