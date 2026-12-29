/* What the runtime keeps in its last pages of flash. The compass of a real board has to be calibrated once, by tilting the
   board until every light is on. The simulated one lies on a table for ever, so it comes calibrated. */
struct pair { char key[16]; int value[8]; };
const struct { unsigned magic, size; struct pair pairs[1]; } settings __attribute__((section(".settings"), used)) = {
    0xCAFE, 1, {{"compassCal", {0, 0, 0, 1024, 1024, 1024, 48000}}}};
