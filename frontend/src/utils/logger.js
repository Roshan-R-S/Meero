const isDev = import.meta.env.DEV;
const safeEvent = (event) => (typeof event === "string" ? event : "meero_ui_event");

export const logger = {
  log: (event) => {
    if (isDev) console.log(safeEvent(event));
  },
  error: (event) => {
    console.error(safeEvent(event));
  },
};
