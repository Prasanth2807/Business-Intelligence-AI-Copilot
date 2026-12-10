
// ==========================================
// 1. GET EXISTING HTML ELEMENTS
// ==========================================

// Get the main chat elements.
const questionInput = document.getElementById("questionInput");
const sendButton = document.getElementById("sendButton");
const sourceSelect = document.getElementById("sourceSelect");
const messageList = document.getElementById("messageList");
const welcomeBlock = document.getElementById("welcomeBlock");

// Get the PDF upload elements.
const pdfInput = document.getElementById("pdfInput");
const uploadStatus = document.getElementById("uploadStatus");
const uploadedFileName = document.getElementById("uploadedFileName");
const uploadStatusText = document.getElementById("uploadStatusText");

// Get the PDF search controls.
const pdfScopeBar = document.getElementById("pdfScopeBar");
const pdfScopeSelect = document.getElementById("pdfScopeSelect");
const pdfScopeHint = document.getElementById("pdfScopeHint");
const pdfLibraryCount = document.getElementById("pdfLibraryCount");

const managePdfLibraryButton =
    document.getElementById("managePdfLibraryButton");

const pdfLibraryPanel =
    document.getElementById("pdfLibraryPanel");

const pdfDocumentList =
    document.getElementById("pdfDocumentList");

const pdfLibrarySummary =
    document.getElementById("pdfLibrarySummary");

// Get other application elements.
const toast = document.getElementById("toast");
const sidebar = document.getElementById("sidebar");
const backdrop = document.getElementById("mobileBackdrop");


// ==========================================
// 2. APPLICATION STATE
// ==========================================

// Store the current conversation ID.
let threadId = null;

// Track whether a request or upload is running.
let isSending = false;
let isUploading = false;

// Store conversation titles.
let conversationTitles = [];

// Store uploaded PDF information.
let pdfDocuments = [];

// Search all uploaded PDFs by default.
let pdfScope = "all";

// Store filenames selected by the user.
let selectedPdfFilenames = [];

// Allow multiple PDFs to be uploaded together.
if (pdfInput) {
    pdfInput.multiple = true;
}


// ==========================================
// 3. GENERAL HELPER FUNCTIONS
// ==========================================

// Display a notification.
function showToast(message) {

    if (!toast) return;

    toast.textContent = message;
    toast.classList.add("show");

    window.clearTimeout(showToast.timer);

    window.setTimeout(() => {
        toast.classList.remove("show");
    }, 3600);
}


// Escape special HTML characters.
function escapeHtml(value) {

    return String(value ?? "").replace(/[&<>"']/g, character => ({
        "&": "&amp;",
        "<": "&lt;",
        ">": "&gt;",
        '"': "&quot;",
        "'": "&#039;"
    })[character]);
}


// Scroll to the latest message.
function scrollMessagesToBottom() {

    if (!messageList) return;

    requestAnimationFrame(() => {

        messageList.scrollTo({
            top: messageList.scrollHeight,
            behavior: "smooth"
        });

    });
}


// Automatically adjust the question input height.
function resizeInput() {

    if (!questionInput) return;

    questionInput.style.height = "auto";

    questionInput.style.height =
        `${Math.min(questionInput.scrollHeight, 150)}px`;
}


// ==========================================
// 4. DISPLAY CHAT MESSAGES
// ==========================================

// Add a user or assistant message.
function addMessage(role, text, extraHtml = "") {

    if (!messageList) return null;

    // Hide the welcome screen.
    welcomeBlock?.classList.add("hidden");

    // Create the message container.
    const wrapper = document.createElement("article");

    const messageClass = role === "user"
        ? "user-message"
        : "assistant-message";

    wrapper.className = `message ${messageClass}`;

    const roleLabel = role === "user"
        ? "YOU"
        : "INSIGHT COPILOT";

    const safeText = escapeHtml(text).replace(/\n/g, "<br>");

    wrapper.innerHTML = `
        <div class="message-role">${roleLabel}</div>

        <div class="message-bubble">
            <div class="message-content">${safeText}</div>

            ${extraHtml}
        </div>
    `;

    messageList.appendChild(wrapper);

    scrollMessagesToBottom();

    return wrapper;
}


// ==========================================
// 5. DISPLAY BUSINESS DATABASE RESULTS
// ==========================================

// Build an HTML table from business database results.
function makeBusinessHtml(data) {

    if (!data || typeof data !== "object") {
        return "";
    }

    let html = "";

    if (Array.isArray(data.results) && data.results.length > 0) {

        const columns = Object.keys(data.results[0]);

        html += `
            <div class="result-table-wrap">

                <table class="result-table">

                    <thead>
                        <tr>
                            ${columns.map(column => `
                                <th>${escapeHtml(
                                    column.replace(/_/g, " ")
                                )}</th>
                            `).join("")}
                        </tr>
                    </thead>

                    <tbody>
                        ${data.results.map(row => `
                            <tr>
                                ${columns.map(column => `
                                    <td>${escapeHtml(row[column])}</td>
                                `).join("")}
                            </tr>
                        `).join("")}
                    </tbody>

                </table>

            </div>
        `;
    }

    if (data.generated_sql || data.executed_sql) {

        const sql = data.executed_sql || data.generated_sql;

        html += `
            <details class="sql-details">
                <summary>View generated SQL</summary>
                <pre>${escapeHtml(sql)}</pre>
            </details>
        `;
    }

    return html;
}


// ==========================================
// 6. DISPLAY PDF SOURCE CITATIONS
// ==========================================

// Display the source documents used for a PDF answer.
function makePdfHtml(data) {

    if (!data || typeof data !== "object") {
        return "";
    }

    const sources = Array.isArray(data.sources)
        ? data.sources
        : [];

    if (sources.length === 0) {
        return "";
    }

    let html = '<div class="source-list">';

    for (const source of sources) {

        html += `
            <div class="source-card">

                <div class="source-title">
                    ${escapeHtml(source.filename || "PDF source")}
                </div>

                <div class="source-meta">
                    Page ${escapeHtml(source.page ?? "—")}
                    ·
                    Chunk ${escapeHtml(source.chunk ?? "—")}
                </div>

                <div class="source-quote">
                    “${escapeHtml(source.evidence_quote || "")}”
                </div>

            </div>
        `;
    }

    html += "</div>";

    return html;
}


// ==========================================
// 7. DISPLAY THE COMPLETE AI RESPONSE
// ==========================================

// Combine the answer, business results, and PDF citations.
function renderAssistantResponse(data) {

    let answer =
        data?.answer ||
        data?.message ||
        data?.business_data?.answer ||
        data?.pdf_data?.answer ||
        "No answer was returned.";

    if (
        data?.status === "waiting_for_clarification" &&
        data?.clarification_question
    ) {
        answer = data.clarification_question;
    }

    let extraHtml = "";

    if (data?.business_data) {
        extraHtml += makeBusinessHtml(data.business_data);
    }

    if (data?.pdf_data) {
        extraHtml += makePdfHtml(data.pdf_data);
    }

    addMessage("assistant", answer, extraHtml);
}


// ==========================================
// 8. PREPARE PDF LIBRARY CONTROLS
// ==========================================

// Create the PDF selection buttons.
function preparePdfLibraryControls() {

    if (!pdfLibraryPanel) return;

    const actions = pdfLibraryPanel.querySelector(
        ".pdf-library-actions"
    );

    if (!actions) return;

    if (!document.getElementById("selectAllPdfsButton")) {

        const selectAllButton = document.createElement("button");

        selectAllButton.id = "selectAllPdfsButton";
        selectAllButton.className = "text-button";
        selectAllButton.type = "button";
        selectAllButton.textContent = "Select all";

        actions.appendChild(selectAllButton);
    }

    if (!document.getElementById("clearPdfSelectionButton")) {

        const clearButton = document.createElement("button");

        clearButton.id = "clearPdfSelectionButton";
        clearButton.className = "text-button";
        clearButton.type = "button";
        clearButton.textContent = "Clear selection";

        actions.appendChild(clearButton);
    }
}


// ==========================================
// 9. PDF SEARCH SCOPE
// ==========================================

// Add the Selected PDFs option to the dropdown.
function preparePdfScopeOptions() {

    if (!pdfScopeSelect) return;

    const selectedOption = pdfScopeSelect.querySelector(
        'option[value="__selected__"]'
    );

    if (!selectedOption) {

        const option = document.createElement("option");

        option.value = "__selected__";
        option.textContent = "Selected PDFs";

        pdfScopeSelect.appendChild(option);
    }
}


// Update the PDF search summary.
function updatePdfScopeSummary() {

    const total = pdfDocuments.length;
    const selectedCount = selectedPdfFilenames.length;

    if (pdfLibraryCount) {

        pdfLibraryCount.textContent =
            `${total} PDF${total === 1 ? "" : "s"}`;
    }

    if (pdfScope === "all") {

        if (pdfScopeSelect) {
            pdfScopeSelect.value = "__all__";
        }

        if (pdfScopeHint) {
            pdfScopeHint.textContent = "Searching all PDFs";
        }

        if (pdfLibrarySummary) {
            pdfLibrarySummary.textContent =
                `${total} document${total === 1 ? "" : "s"} available`;
        }

    } else {

        if (pdfScopeSelect) {
            pdfScopeSelect.value = "__selected__";
        }

        if (pdfScopeHint) {
            pdfScopeHint.textContent = `${selectedCount} selected`;
        }

        if (pdfLibrarySummary) {
            pdfLibrarySummary.textContent = `${selectedCount} selected`;
        }
    }

    if (managePdfLibraryButton) {
        managePdfLibraryButton.disabled = total === 0;
    }
}


// Switch between all documents and selected documents.
function setPdfScope(value) {

    pdfScope = value === "__selected__"
        ? "selected"
        : "all";

    updatePdfScopeSummary();

    if (!pdfLibraryPanel) return;

    if (pdfScope === "selected") {

        pdfLibraryPanel.classList.remove("hidden");
        pdfLibraryPanel.open = true;

    } else {

        pdfLibraryPanel.open = false;
        pdfLibraryPanel.classList.add("hidden");
    }

    managePdfLibraryButton?.setAttribute(
        "aria-expanded",
        String(pdfLibraryPanel.open)
    );
}


// Show PDF controls only for PDF-related sources.
function updatePdfLibraryVisibility() {

    if (!sourceSelect || !pdfScopeBar) return;

    const source = sourceSelect.value;

    const pdfMode =
        source === "pdf" || source === "both";

    pdfScopeBar.classList.toggle("hidden", !pdfMode);

    if (!pdfMode) {

        if (pdfLibraryPanel) {
            pdfLibraryPanel.open = false;
            pdfLibraryPanel.classList.add("hidden");
        }

        managePdfLibraryButton?.setAttribute(
            "aria-expanded",
            "false"
        );

        return;
    }

    if (pdfLibraryPanel) {

        pdfLibraryPanel.classList.toggle(
            "hidden",
            !pdfLibraryPanel.open
        );
    }
}


// ==========================================
// 10. DISPLAY THE UPLOADED PDF LIBRARY
// ==========================================

// Display uploaded PDFs as selectable documents.
function renderPdfDocuments() {

    const total = pdfDocuments.length;

    const documentCount =
        document.getElementById("documentCount");

    if (documentCount) {
        documentCount.textContent = String(total);
    }

    if (uploadStatus && uploadedFileName && uploadStatusText) {

        if (total > 0) {

            uploadStatus.classList.remove("hidden");

            uploadedFileName.textContent =
                `${total} PDF${total === 1 ? "" : "s"} in library`;

            if (!isUploading) {
                uploadStatusText.textContent = "Ready to search";
            }

        } else {

            uploadStatus.classList.add("hidden");

            uploadedFileName.textContent = "0 PDFs uploaded";
        }
    }

    const availableNames = new Set(
        pdfDocuments.map(pdf => pdf.filename)
    );

    selectedPdfFilenames = selectedPdfFilenames.filter(
        filename => availableNames.has(filename)
    );

    if (!pdfDocumentList) return;

    if (total === 0) {

        pdfDocumentList.innerHTML = `
            <div class="pdf-empty-state">
                No PDFs uploaded yet. Use Add PDF to upload documents.
            </div>
        `;

    } else {

        pdfDocumentList.innerHTML = pdfDocuments.map(pdf => {

            const filename = pdf.filename;

            const checked = selectedPdfFilenames.includes(filename)
                ? "checked"
                : "";

            return `
                <div class="pdf-document-row">

                    <label class="pdf-document-option">

                        <input
                            class="pdf-document-checkbox"
                            type="checkbox"
                            data-select-filename="${escapeHtml(filename)}"
                            ${checked}
                        >

                        <span title="${escapeHtml(filename)}">
                            ${escapeHtml(filename)}
                            <small>
                                ${escapeHtml(pdf.page_count ?? "—")} pages
                                ·
                                ${escapeHtml(pdf.chunk_count ?? "—")} chunks
                            </small>
                        </span>

                    </label>

                    <div class="pdf-document-actions">

                        <button
                            class="delete-pdf-button"
                            type="button"
                            data-delete-filename="${escapeHtml(filename)}"
                        >
                            Remove
                        </button>

                    </div>

                </div>
            `;

        }).join("");
    }

    updatePdfScopeSummary();
}


// ==========================================
// 11. LOAD THE PDF LIBRARY FROM FASTAPI
// ==========================================

// Retrieve uploaded PDFs from the backend.
async function loadPdfDocuments() {

    if (!pdfDocumentList) return;

    pdfDocumentList.innerHTML = `
        <div class="pdf-empty-state">
            Loading PDF library…
        </div>
    `;

    try {

        const response = await fetch("/pdfs");

        const responseData =
            await response.json().catch(() => ({}));

        if (!response.ok) {

            throw new Error(
                responseData.detail ||
                `Could not load PDFs (${response.status})`
            );
        }

        pdfDocuments = Array.isArray(responseData.documents)
            ? responseData.documents
            : [];

        renderPdfDocuments();

    } catch (error) {

        pdfDocuments = [];

        pdfDocumentList.innerHTML = `
            <div class="pdf-empty-state">
                Could not load PDF library:
                ${escapeHtml(error.message)}
            </div>
        `;

        if (pdfLibraryCount) {
            pdfLibraryCount.textContent = "Unavailable";
        }

        if (pdfLibrarySummary) {
            pdfLibrarySummary.textContent = "Connection error";
        }

        showToast(error.message);
    }
}


// ==========================================
// 12. DELETE A PDF
// ==========================================

// Remove a PDF from the backend library.
async function deletePdf(filename) {

    const confirmed = window.confirm(
        `Remove "${filename}" from your PDF library?`
    );

    if (!confirmed) return;

    try {

        const response = await fetch("/pdfs/delete", {

            method: "POST",

            headers: {
                "Content-Type": "application/json"
            },

            body: JSON.stringify({
                filename: filename
            })
        });

        const responseData =
            await response.json().catch(() => ({}));

        if (!response.ok) {

            throw new Error(
                responseData.detail ||
                `Could not remove PDF (${response.status})`
            );
        }

        selectedPdfFilenames =
            selectedPdfFilenames.filter(
                name => name !== filename
            );

        await loadPdfDocuments();

        showToast("PDF removed successfully.");

    } catch (error) {

        showToast(error.message);
    }
}


// ==========================================
// 13. SELECT OR CLEAR PDF DOCUMENTS
// ==========================================

// Select every document in the library.
function selectAllPdfs() {

    selectedPdfFilenames = pdfDocuments.map(
        pdf => pdf.filename
    );

    pdfScope = "selected";

    renderPdfDocuments();

    setPdfScope("__selected__");
}


// Clear all selected documents.
function clearPdfSelection() {

    selectedPdfFilenames = [];

    pdfScope = "selected";

    renderPdfDocuments();

    setPdfScope("__selected__");
}


// ==========================================
// 14. CONVERSATION HISTORY
// ==========================================

// Add the question to the recent conversation list.
function addConversationTitle(question) {

    const title = question.length > 34
        ? `${question.slice(0, 34)}…`
        : question;

    if (conversationTitles[0] !== title) {
        conversationTitles.unshift(title);
    }

    conversationTitles = conversationTitles.slice(0, 12);

    const conversationList =
        document.getElementById("conversationList");

    if (!conversationList) return;

    conversationList.innerHTML = "";

    conversationTitles.forEach(item => {

        const button = document.createElement("button");

        button.className = "history-item";
        button.type = "button";
        button.textContent = item;
        button.title = item;

        conversationList.appendChild(button);
    });
}


// ==========================================
// 15. SEND A QUESTION TO FASTAPI
// ==========================================

// Send the user's question to the /chat endpoint.
async function sendQuestion() {

    if (!questionInput || !sourceSelect || !sendButton) return;

    const question = questionInput.value.trim();

    if (!question || isSending) return;

    const source = sourceSelect.value;

    const pdfMode =
        source === "pdf" || source === "both";

    if (source === "pdf" && pdfDocuments.length === 0) {

        showToast("Upload at least one PDF first.");

        return;
    }

    if (
        pdfMode &&
        pdfScope === "selected" &&
        selectedPdfFilenames.length === 0
    ) {

        showToast("Select at least one PDF to search.");

        if (pdfLibraryPanel) {
            pdfLibraryPanel.classList.remove("hidden");
            pdfLibraryPanel.open = true;
        }

        return;
    }

    addMessage("user", question);

    questionInput.value = "";

    resizeInput();

    const loadingMessage = addMessage(
        "assistant",
        "Thinking…"
    );

    isSending = true;

    sendButton.disabled = true;

    try {

        const requestBody = {
            question: question,
            source: source
        };

        if (pdfMode) {

            requestBody.pdf_scope = pdfScope;

            requestBody.pdf_filenames =
                pdfScope === "selected"
                    ? [...selectedPdfFilenames]
                    : [];
        }

        if (threadId) {
            requestBody.thread_id = threadId;
        }

        const response = await fetch("/chat", {

            method: "POST",

            headers: {
                "Content-Type": "application/json"
            },

            body: JSON.stringify(requestBody)
        });

        const responseData =
            await response.json().catch(() => ({}));

        if (!response.ok) {

            const detail =
                responseData.detail ||
                responseData.message ||
                `Request failed (${response.status})`;

            throw new Error(
                typeof detail === "string"
                    ? detail
                    : JSON.stringify(detail)
            );
        }

        if (responseData.thread_id) {
            threadId = responseData.thread_id;
        }

        loadingMessage?.remove();

        renderAssistantResponse(responseData);

        addConversationTitle(question);

    } catch (error) {

        loadingMessage?.remove();

        addMessage(
            "assistant",
            `I couldn't complete that request: ${error.message}`
        );

        showToast("The request could not be completed.");

    } finally {

        isSending = false;

        sendButton.disabled = false;

        questionInput.focus();
    }
}


// ==========================================
// 16. UPLOAD MULTIPLE PDF FILES
// ==========================================

// Upload the selected files one at a time.
async function uploadPdfFiles(fileList) {

    const files = Array.from(fileList || []);

    if (files.length === 0 || isUploading) return;

    const invalidFiles = files.filter(file =>

        file.type !== "application/pdf" &&
        !file.name.toLowerCase().endsWith(".pdf")

    );

    if (invalidFiles.length > 0) {

        showToast(
            `These files are not PDFs: ${invalidFiles.map(file => file.name).join(", ")}`
        );

        return;
    }

    isUploading = true;

    uploadStatus?.classList.remove("hidden");

    let successfulUploads = 0;

    const failedUploads = [];

    try {

        for (let index = 0; index < files.length; index += 1) {

            const file = files[index];

            if (uploadedFileName) {
                uploadedFileName.textContent = file.name;
            }

            if (uploadStatusText) {
                uploadStatusText.textContent =
                    `Uploading ${index + 1} of ${files.length}…`;
            }

            const formData = new FormData();

            formData.append("file", file);

            try {

                const response = await fetch("/upload-pdf", {

                    method: "POST",

                    body: formData
                });

                const responseData =
                    await response.json().catch(() => ({}));

                if (!response.ok) {

                    throw new Error(
                        responseData.detail ||
                        `Upload failed (${response.status})`
                    );
                }

                successfulUploads += 1;

                if (
                    pdfScope === "selected" &&
                    !selectedPdfFilenames.includes(file.name)
                ) {

                    selectedPdfFilenames.push(file.name);
                }

            } catch (error) {

                failedUploads.push(
                    `${file.name}: ${error.message}`
                );
            }
        }

        await loadPdfDocuments();

        if (failedUploads.length === 0) {

            if (uploadStatusText) {
                uploadStatusText.textContent = "Upload complete";
            }

            showToast(
                `${successfulUploads} PDF${successfulUploads === 1 ? "" : "s"} uploaded successfully.`
            );

        } else {

            if (uploadStatusText) {
                uploadStatusText.textContent = "Some uploads failed";
            }

            showToast(
                `${successfulUploads} uploaded; ${failedUploads.length} failed. ${failedUploads[0]}`
            );
        }

    } finally {

        isUploading = false;

        renderPdfDocuments();
    }
}


// ==========================================
// 17. START A NEW CONVERSATION
// ==========================================

// Clear the current messages without deleting PDFs.
function clearConversation() {

    threadId = null;

    if (messageList) {
        messageList.innerHTML = "";
    }

    welcomeBlock?.classList.remove("hidden");

    if (questionInput) {
        questionInput.value = "";
        resizeInput();
        questionInput.focus();
    }
}


// ==========================================
// 18. INITIALIZE PDF CONTROLS
// ==========================================

// IMPORTANT: Create these buttons BEFORE registering their listeners.
// This prevents null.addEventListener errors.
preparePdfLibraryControls();

// Add the Selected PDFs option before registering the dropdown listener.
preparePdfScopeOptions();


// ==========================================
// 19. PDF CONTROL EVENT LISTENERS
// ==========================================

// Change between searching all PDFs and selected PDFs.
pdfScopeSelect?.addEventListener("change", event => {

    setPdfScope(event.target.value);
});


// Open or close the PDF management panel.
managePdfLibraryButton?.addEventListener("click", async () => {

    const willOpen = !pdfLibraryPanel.open;

    pdfLibraryPanel.open = willOpen;

    pdfLibraryPanel.classList.toggle(
        "hidden",
        !willOpen
    );

    managePdfLibraryButton.setAttribute(
        "aria-expanded",
        String(willOpen)
    );

    if (willOpen) {
        await loadPdfDocuments();
    }
});


// Keep the Manage button synchronized with the details panel.
pdfLibraryPanel?.addEventListener("toggle", () => {

    managePdfLibraryButton?.setAttribute(
        "aria-expanded",
        String(pdfLibraryPanel.open)
    );

    pdfLibraryPanel.classList.toggle(
        "hidden",
        !pdfLibraryPanel.open
    );
});


// Select all uploaded PDFs.
document.getElementById("selectAllPdfsButton")
    ?.addEventListener("click", selectAllPdfs);


// Clear the selected PDF list.
document.getElementById("clearPdfSelectionButton")
    ?.addEventListener("click", clearPdfSelection);


// Refresh the PDF library.
document.getElementById("refreshPdfListButton")
    ?.addEventListener("click", loadPdfDocuments);


// Detect changes to document checkboxes.
pdfDocumentList?.addEventListener("change", event => {

    const checkbox = event.target.closest(
        ".pdf-document-checkbox"
    );

    if (!checkbox) return;

    const filename = checkbox.dataset.selectFilename;

    if (checkbox.checked) {

        if (!selectedPdfFilenames.includes(filename)) {
            selectedPdfFilenames.push(filename);
        }

    } else {

        selectedPdfFilenames =
            selectedPdfFilenames.filter(
                name => name !== filename
            );
    }

    pdfScope = "selected";

    updatePdfScopeSummary();
});


// Detect clicks on Remove buttons.
pdfDocumentList?.addEventListener("click", event => {

    const deleteButton = event.target.closest(
        ".delete-pdf-button"
    );

    if (!deleteButton) return;

    deletePdf(deleteButton.dataset.deleteFilename);
});


// ==========================================
// 20. UPLOAD AND CHAT EVENT LISTENERS
// ==========================================

// Open the PDF file picker.
document.getElementById("uploadButton")
    ?.addEventListener("click", () => {

        pdfInput?.click();
    });


// Upload the selected PDF files.
pdfInput?.addEventListener("change", event => {

    uploadPdfFiles(event.target.files);

    pdfInput.value = "";
});


// Send a question when the send button is clicked.
sendButton?.addEventListener("click", sendQuestion);


// Send a question when Enter is pressed.
questionInput?.addEventListener("keydown", event => {

    if (
        event.key === "Enter" &&
        !event.shiftKey
    ) {

        event.preventDefault();

        sendQuestion();
    }
});


// Resize the input while the user types.
questionInput?.addEventListener("input", resizeInput);


// Update PDF controls when the source changes.
sourceSelect?.addEventListener(
    "change",
    updatePdfLibraryVisibility
);


// Start a new conversation.
document.getElementById("newChatButton")
    ?.addEventListener("click", clearConversation);


// Fill the input when a suggestion card is clicked.
document.querySelectorAll(".suggestion-card")
    .forEach(card => {

        card.addEventListener("click", () => {

            if (!questionInput) return;

            questionInput.value =
                card.dataset.prompt || "";

            resizeInput();

            questionInput.focus();
        });
    });


// ==========================================
// 21. DOCUMENTS SIDEBAR BUTTON
// ==========================================

// Open the PDF library from Documents navigation.
document.getElementById("documentsNav")
    ?.addEventListener("click", async () => {

        if (sourceSelect) {
            sourceSelect.value = "pdf";
        }

        updatePdfLibraryVisibility();

        if (pdfLibraryPanel) {

            pdfLibraryPanel.classList.remove("hidden");

            pdfLibraryPanel.open = true;
        }

        managePdfLibraryButton?.setAttribute(
            "aria-expanded",
            "true"
        );

        await loadPdfDocuments();
    });


// ==========================================
// 22. THEME CONTROLS
// ==========================================

// Restore the saved theme when the page opens.
const savedTheme = localStorage.getItem("copilot-theme");

const themeToggle =
    document.getElementById("themeToggle");

if (savedTheme === "light") {

    document.body.classList.add("light-theme");

    if (themeToggle) {
        themeToggle.textContent = "☾";
    }
}


// Switch between dark and light themes.
themeToggle?.addEventListener("click", () => {

    document.body.classList.toggle("light-theme");

    const isLight =
        document.body.classList.contains("light-theme");

    localStorage.setItem(
        "copilot-theme",
        isLight ? "light" : "dark"
    );

    themeToggle.textContent =
        isLight ? "☾" : "☼";
});


// ==========================================
// 23. MOBILE SIDEBAR
// ==========================================

// Open the mobile sidebar.
document.getElementById("mobileMenuButton")
    ?.addEventListener("click", () => {

        document.body.classList.add("sidebar-open");
    });


// Close the mobile sidebar.
backdrop?.addEventListener("click", () => {

    document.body.classList.remove("sidebar-open");
});


// Close the mobile sidebar after choosing Documents.
document.getElementById("documentsNav")
    ?.addEventListener("click", () => {

        document.body.classList.remove("sidebar-open");
    });


// ==========================================
// 24. APPLICATION INITIALIZATION
// ==========================================

// Load the uploaded PDF library.
loadPdfDocuments();

// Display the correct PDF controls.
updatePdfLibraryVisibility();

// Set the initial input height.
resizeInput();

// Focus the question box.
questionInput?.focus();
