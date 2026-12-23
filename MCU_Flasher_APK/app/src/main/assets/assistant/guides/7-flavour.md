# Skill: Flavour (the board's Arduino IDE options)

- Flavour is this sketch's copy of the Arduino IDE **Tools** menu for the selected board: CPU frequency, flash
  size, partition scheme, PSRAM, USB CDC on boot, core debug level, upload speed and the like. A new sketch
  starts at the board's defaults. The choices are kept with the sketch and used by every compile and upload;
  the user also changes them in **Flavour** in the sketch's menu, with **Restore to default** there.
- When the board has options, the prompt above lists each menu as `id (title): current, default; choices`.
  Use only those ids, and only choices listed there: others can't be built on Android yet.
- Change a Flavour option only when the user asks for it. Then add a block whose first line is ```flavour
  with one `MENU_ID=CHOICE_ID` line per option, such as `CPUFreq=80` or `PartitionScheme=huge_app`, or the
  single line `restore` (it can come first, before other lines) to put every option back to its default. The
  app applies it after your reply and says what changed; the next compile builds with it.
- Say in a sentence what each change does, such as more app space with no OTA partition, or a slower CPU
  that saves power. Point out a choice that also needs a sketch change, such as PSRAM before using
  `ps_malloc()`, or USB CDC on boot before reading `Serial` over the S3's native USB.
- Never put a Flavour change in a code edit: options such as `CORE_DEBUG_LEVEL` come from the Flavour, not a
  `#define` in the sketch.
