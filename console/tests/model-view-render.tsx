import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { Instance } from "../src/App.tsx";
import type { Adm } from "../src/types.ts";

export function render(tab: string, adm: Adm) {
  return renderToStaticMarkup(
    createElement(Instance, {
      adm,
      route: { view: "adms", adm: adm.id, tab, request: "", conversation: "" },
      busy: false,
      onChanged: () => {},
      run: () => {},
      exportSnapshot: () => {},
      clone: () => {},
    }),
  );
}
