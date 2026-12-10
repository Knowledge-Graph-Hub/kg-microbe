// Resolve an exact material-label fragment locally on the KG-Microbe documentation page.
(() => {
    const prefix = "#bacdive.material-label:";
    const output = document.getElementById("bacdive-material-label-result");

    function showLabel() {
        const fragment = window.location.hash;
        output.hidden = !fragment.startsWith(prefix);
        output.textContent = "";
        if (output.hidden) return;
        const encoded = fragment.slice(prefix.length);
        try {
            const label = decodeURIComponent(encoded);
            const canonical = encodeURIComponent(label).replace(
                /[!'()*]/g, character => "%" + character.charCodeAt(0).toString(16).toUpperCase()
            );
            output.textContent = label && canonical === encoded
                ? "BacDive material source spelling: " + label
                : "Invalid BacDive material-label identifier.";
        } catch (error) {
            if (!(error instanceof URIError)) throw error;
            output.textContent = "Invalid BacDive material-label identifier.";
        }
        output.scrollIntoView();
    }

    window.addEventListener("hashchange", showLabel);
    showLabel();
})();
