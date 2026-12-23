The workspace contains `roomkit`, a small meeting-room booking library, with its tests in `tests/`.
Users have reported four problems:

1. Booking a room from 10:00 to 11:00 fails if someone already has it from 9:00 to 10:00.
2. A monthly booking that starts on 31 January goes to 28 February and then stays on the 28th for the rest of the year. It should use the 31st in months that have one, and the last day of the month otherwise.
3. When an invoice is split between several people, the shares sometimes do not add up to the total. They must always add up exactly, in whole cents, and no two shares may differ by more than one cent.
4. The room cache throws out rooms that were just looked up. It should discard the room that has gone unused for longest.

Fix all four in the library. Keep the public function names and signatures the same, and do not edit the existing tests.
Run the tests with `python3 -m unittest discover -s tests -t .`
