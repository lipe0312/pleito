document.addEventListener("click", function (evento) {
  var botao = evento.target.closest("[data-copiar]");
  if (!botao) {
    return;
  }
  var alvo = document.getElementById(botao.dataset.copiar);
  var avisar = function (texto) {
    botao.textContent = texto;
  };
  if (!navigator.clipboard) {
    avisar(botao.dataset.falha);
    return;
  }
  navigator.clipboard.writeText(alvo.textContent).then(
    function () {
      avisar(botao.dataset.copiado);
    },
    function () {
      avisar(botao.dataset.falha);
    }
  );
});
