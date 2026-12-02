import { Editor, Extension } from "@tiptap/core";
import StarterKit from "@tiptap/starter-kit";

const AtributosEditoriais = Extension.create({
  name: "atributosEditoriais",
  addGlobalAttributes() {
    return [
      {
        types: ["paragraph", "heading", "blockquote", "listItem", "codeBlock"],
        attributes: {
          id: { default: null },
          lang: { default: null },
        },
      },
    ];
  },
});

const formato = [
  ["Negrito", "bold", "toggleBold"],
  ["Itálico", "italic", "toggleItalic"],
  ["Título", "heading", "toggleHeading", { level: 2 }],
  ["Lista", "bulletList", "toggleBulletList"],
  ["Lista numerada", "orderedList", "toggleOrderedList"],
  ["Citação", "blockquote", "toggleBlockquote"],
];

function ativar(wrapper) {
  const campo = wrapper.querySelector("textarea");
  const bar = wrapper.querySelector("[data-editor-toolbar]");
  const area = wrapper.querySelector("[data-editor-area]");
  const fonte = wrapper.querySelector("[data-editor-source]");
  const erro = wrapper.querySelector("[data-editor-error]");
  const linkForm = wrapper.querySelector("[data-editor-link]");
  const linkInput = linkForm.querySelector("input");
  const required = campo.required;
  let visual = false;
  let pronto = false;
  const botoes = formato.map(([label]) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "button";
    button.textContent = label;
    bar.insertBefore(button, bar.querySelector("[data-editor-link-open]"));
    return button;
  });

  const editor = new Editor({
    element: area,
    content: campo.value,
    enableContentCheck: true,
    extensions: [
      StarterKit.configure({
        heading: { levels: [2, 3, 4, 5] },
        link: { openOnClick: false, autolink: false, linkOnPaste: false, HTMLAttributes: { target: null } },
      }),
      AtributosEditoriais,
    ],
    editorProps: {
      attributes: {
        role: "textbox",
        "aria-multiline": "true",
        "aria-labelledby": campo.id + "-etiqueta",
      },
    },
    onUpdate({ editor }) {
      if (visual) campo.value = editor.isEmpty ? "" : editor.getHTML();
      erro.hidden = true;
    },
    onContentError() {
      pronto = false;
    },
  });

  function atualizarBotoes() {
    botoes.forEach((button, index) => {
      const [, nome, , attrs] = formato[index];
      button.setAttribute("aria-pressed", String(editor.isActive(nome, attrs)));
    });
  }

  function alternar(ativarVisual) {
    visual = ativarVisual;
    campo.hidden = visual;
    campo.required = required && !visual;
    area.hidden = !visual;
    bar.hidden = !visual;
    fonte.textContent = visual ? "Editar HTML" : "Editor visual";
    linkForm.hidden = true;
    erro.hidden = true;
  }

  function mostrarVisual(foco = false) {
    pronto = true;
    try {
      editor.commands.setContent(campo.value, { emitUpdate: false, errorOnInvalidContent: true });
    } catch {
      pronto = false;
    }
    alternar(pronto);
    if (!pronto) {
      erro.textContent = "Há elementos que precisam ser editados no modo HTML.";
      erro.hidden = false;
    } else if (foco) {
      editor.commands.focus();
    }
  }

  botoes.forEach((button, index) => {
    button.addEventListener("click", () => {
      const [, , comando, attrs] = formato[index];
      editor.chain().focus()[comando](attrs).run();
    });
  });
  editor.on("transaction", atualizarBotoes);
  atualizarBotoes();
  fonte.addEventListener("click", () => {
    if (visual) {
      alternar(false);
      campo.focus();
    } else {
      mostrarVisual(true);
    }
  });

  bar.querySelector("[data-editor-link-open]").addEventListener("click", () => {
    linkInput.value = editor.getAttributes("link").href || "";
    linkForm.hidden = false;
    linkInput.focus();
  });
  linkForm.querySelector("[data-editor-link-save]").addEventListener("click", () => {
    const href = linkInput.value.trim();
    if (href && !/^(https?:\/\/|mailto:|\/(?!\/)|#)/i.test(href)) {
      linkInput.setCustomValidity("Use um endereço HTTP, HTTPS, de e-mail ou um endereço interno.");
      linkInput.reportValidity();
      return;
    }
    const alteracao = editor.chain().focus().extendMarkRange("link");
    if (href) {
      alteracao.setLink({ href }).run();
    } else {
      alteracao.unsetLink().run();
    }
    linkForm.hidden = true;
  });
  linkInput.addEventListener("input", () => linkInput.setCustomValidity(""));
  linkInput.addEventListener("keydown", event => {
    if (event.key === "Enter") {
      event.preventDefault();
      linkForm.querySelector("[data-editor-link-save]").click();
    }
  });
  linkForm.querySelector("[data-editor-link-cancel]").addEventListener("click", () => {
    linkInput.setCustomValidity("");
    linkForm.hidden = true;
    editor.commands.focus();
  });

  campo.form.addEventListener("submit", event => {
    if (visual && required && editor.isEmpty && event.submitter?.value !== "despublicar") {
      event.preventDefault();
      erro.textContent = "Escreva o conteúdo.";
      erro.hidden = false;
      editor.commands.focus();
    }
  });
  fonte.hidden = false;
  mostrarVisual();
}

function ativarEditores() {
  document.querySelectorAll("[data-richtext]:not([data-editor-pronto])").forEach(elemento => {
    elemento.dataset.editorPronto = "";
    ativar(elemento);
  });
}
document.addEventListener("ownpaper:editor-added", ativarEditores);
ativarEditores();
