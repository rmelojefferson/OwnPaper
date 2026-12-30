import { Editor, Extension } from "@tiptap/core";
import { Table, TableKit } from "@tiptap/extension-table";
import StarterKit from "@tiptap/starter-kit";

const AtributosEditoriais = Extension.create({
  name: "atributosEditoriais",
  addGlobalAttributes() {
    return [
      {
        types: ["paragraph", "heading", "blockquote", "listItem", "codeBlock", "table", "tableRow", "tableHeader", "tableCell"],
        attributes: {
          id: { default: null },
          lang: { default: null },
        },
      },
      { types: ["tableHeader"], attributes: { scope: { default: null } } },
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

const TabelaEditorial = Table.extend({
  parseHTML() {
    return [
      ...this.parent(),
      { tag: "table > thead", skip: true },
      { tag: "table > tbody", skip: true },
      { tag: "table > colgroup", ignore: true },
    ];
  },
});

const tabela = [
  ["Inserir tabela 3 × 3", "insertTable", { rows: 3, cols: 3, withHeaderRow: true }],
  ["Adicionar linha abaixo", "addRowAfter"],
  ["Adicionar coluna à direita", "addColumnAfter"],
  ["Alternar cabeçalho da linha", "toggleHeaderRow"],
  ["Excluir linha", "deleteRow"],
  ["Excluir coluna", "deleteColumn"],
  ["Excluir tabela", "deleteTable"],
];

function ativarVinculos(wrapper, editor, erro) {
  const menu = wrapper.querySelector("[data-editor-complemento-menu]");
  if (!menu) return () => {};
  const grupo = wrapper.closest("form").querySelector('[data-formset="complementos"]');
  const escolher = menu.querySelector("select");
  let selecao;

  function fechar() {
    selecao?.botao.setAttribute("aria-expanded", "false");
    selecao = null;
    menu.hidden = true;
  }

  function avisar(mensagem) {
    erro.textContent = mensagem;
    erro.hidden = false;
  }

  function opcoes(tipo) {
    const itens = new Map();
    grupo.querySelectorAll("[data-formset-itens] > section").forEach(secao => {
      if (secao.querySelector('select[name$="-tipo"]')?.value !== tipo) return;
      if (secao.querySelector('input[name$="-DELETE"]:checked')) return;
      const chave = secao.querySelector('input[name$="-marcadores"]').value.trim().split(/[,;\s]+/u)[0].toLowerCase();
      if (!/^[\p{L}\p{N}_-]{1,30}$/u.test(chave) || itens.has(chave)) return;
      const titulo = secao.querySelector('input[name$="-titulo"]').value.trim();
      itens.set(chave, titulo ? `${chave} · ${titulo}` : chave);
    });
    return itens;
  }

  wrapper.querySelectorAll("[data-editor-vincular]").forEach(botao => {
    botao.addEventListener("mousedown", event => event.preventDefault());
    botao.addEventListener("click", () => {
      fechar();
      const {doc, selection} = editor.state;
      if (selection.empty || !selection.$to.parent.inlineContent || editor.isActive("codeBlock")) {
        avisar("Selecione o trecho do texto que deve receber o marcador.");
        return;
      }
      const tipo = botao.dataset.editorVincular;
      const itens = opcoes(tipo);
      if (!itens.size) {
        avisar("Cadastre um item desse tipo e preencha seu marcador na seção de complementos.");
        return;
      }
      selecao = {doc, fim: selection.to, tipo, botao};
      escolher.replaceChildren(...Array.from(itens, ([chave, rotulo]) => new Option(rotulo, chave)));
      menu.hidden = false;
      erro.hidden = true;
      botao.setAttribute("aria-expanded", "true");
      escolher.focus();
    });
  });

  menu.querySelector("[data-editor-complemento-aplicar]").addEventListener("click", () => {
    const {doc, fim, tipo} = selecao;
    const chave = escolher.value;
    fechar();
    if (doc !== editor.state.doc || !opcoes(tipo).has(chave)) {
      avisar("O texto ou complemento mudou. Selecione o trecho novamente.");
      return;
    }
    const marcador = editor.schema.text(`[[${tipo}:${chave}]]`);
    editor.view.dispatch(editor.state.tr.insert(fim, marcador));
    editor.commands.focus();
  });
  menu.querySelector("[data-editor-complemento-cancelar]").addEventListener("click", () => {
    fechar();
    editor.commands.focus();
  });
  menu.addEventListener("keydown", event => {
    if (event.key === "Escape") {
      event.preventDefault();
      selecao.botao.focus();
      fechar();
    }
  });
  return fechar;
}

function ativar(wrapper) {
  const campo = wrapper.querySelector("textarea");
  const bar = wrapper.querySelector("[data-editor-toolbar]");
  const area = wrapper.querySelector("[data-editor-area]");
  const fonte = wrapper.querySelector("[data-editor-source]");
  const erro = wrapper.querySelector("[data-editor-error]");
  const linkForm = wrapper.querySelector("[data-editor-link]");
  const linkInput = linkForm.querySelector("input");
  const menuTabela = bar.querySelector("[data-editor-tabela]");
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
  const botoesTabela = tabela.map(([label]) => {
    const botao = document.createElement("button");
    botao.type = "button";
    botao.className = "button";
    botao.textContent = label;
    menuTabela.querySelector("[data-editor-tabela-acoes]").append(botao);
    return botao;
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
      TableKit.configure({ table: false }),
      TabelaEditorial,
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
  const fecharVinculos = ativarVinculos(wrapper, editor, erro);

  function atualizarBotoes() {
    botoes.forEach((button, index) => {
      const [, nome, , attrs] = formato[index];
      button.setAttribute("aria-pressed", String(editor.isActive(nome, attrs)));
    });
    const emTabela = editor.isActive("table");
    botoesTabela.forEach((botao, index) => {
      const [, comando, attrs] = tabela[index];
      botao.disabled = (comando === "insertTable" ? emTabela : !emTabela) || !editor.can()[comando](attrs);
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
    fecharVinculos();
    menuTabela.open = false;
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
  botoesTabela.forEach((botao, index) => {
    botao.addEventListener("click", () => {
      const [, comando, attrs] = tabela[index];
      menuTabela.open = false;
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
    fecharVinculos();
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
