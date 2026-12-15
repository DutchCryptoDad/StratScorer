// Documentation viewer JavaScript

let currentDoc = null;

// Load documentation list on page load
document.addEventListener('DOMContentLoaded', async function() {
    await loadDocsList();
});

/**
 * Load the list of available documentation files
 */
async function loadDocsList() {
    try {
        const response = await fetch('/api/docs/list');
        const docs = await response.json();

        if (docs.error) {
            displayError('Failed to load documentation list: ' + docs.error);
            return;
        }

        displayDocsList(docs);

        // Auto-load first document (START_HERE.md or first alphabetically)
        if (docs.length > 0) {
            await loadDoc(docs[0].filename);
        }

    } catch (error) {
        console.error('Error loading docs list:', error);
        displayError('Failed to load documentation list. Please try again.');
    }
}

/**
 * Display the list of documentation files in the sidebar
 */
function displayDocsList(docs) {
    const docsList = document.getElementById('docsList');
    docsList.innerHTML = '';

    if (docs.length === 0) {
        docsList.innerHTML = '<p class="no-docs">No documentation files found.</p>';
        return;
    }

    docs.forEach(doc => {
        const link = document.createElement('a');
        link.href = '#';
        link.className = 'doc-link';
        link.dataset.filename = doc.filename;

        const displayName = doc.title || formatDocName(doc.name);
        link.textContent = displayName;

        link.addEventListener('click', async function(e) {
            e.preventDefault();
            await loadDoc(doc.filename);
        });

        docsList.appendChild(link);
    });
}

/**
 * Format document name for display (convert underscores, etc.)
 */
function formatDocName(name) {
    // Remove ordering prefixes, replace underscores, and capitalize words.
    return name
        .replace(/^\d+[_ -]+/, '')
        .replace(/_/g, ' ')
        .split(' ')
        .map(word => word.charAt(0).toUpperCase() + word.slice(1).toLowerCase())
        .join(' ');
}

/**
 * Load and display a documentation file
 */
async function loadDoc(filename) {
    const contentDiv = document.getElementById('docsContent');

    // Show loading state
    contentDiv.innerHTML = '<div class="loading">Loading documentation...</div>';

    try {
        const response = await fetch(`/api/docs/content/${encodeURIComponent(filename)}`);
        const data = await response.json();

        if (data.error) {
            displayError('Failed to load document: ' + data.error);
            return;
        }

        // Display the HTML content
        contentDiv.innerHTML = data.html;
        currentDoc = filename;

        // Update active state in sidebar
        updateActiveSidebar(filename);

        // Scroll to top of content
        contentDiv.scrollTop = 0;

        // Add syntax highlighting if needed (optional enhancement)
        highlightCodeBlocks();

        // Keep links between Markdown guides inside the documentation viewer.
        bindDocumentationLinks();

    } catch (error) {
        console.error('Error loading document:', error);
        displayError('Failed to load document. Please try again.');
    }
}

function bindDocumentationLinks() {
    const contentDiv = document.getElementById('docsContent');
    contentDiv.querySelectorAll('a[href]').forEach(link => {
        const href = link.getAttribute('href');
        if (!href || href.includes('://') || href.startsWith('#')) return;

        const [filename, anchor] = href.split("/").pop().split("#");
        if (!filename || !filename.toLowerCase().endsWith('.md')) return;

        link.addEventListener('click', async event => {
            event.preventDefault();
            await loadDoc(filename);
            if (anchor) {
                const target = document.getElementById(anchor);
                if (target && contentDiv.contains(target)) target.scrollIntoView();
            }
        });
    });
}

/**
 * Update the active state in the sidebar
 */
function updateActiveSidebar(filename) {
    // Remove active class from all links
    const links = document.querySelectorAll('.doc-link');
    links.forEach(link => {
        link.classList.remove('active');

        // Add active class to the current document
        if (link.dataset.filename === filename) {
            link.classList.add('active');
        }
    });
}

/**
 * Display an error message
 */
function displayError(message) {
    const contentDiv = document.getElementById('docsContent');
    contentDiv.innerHTML = `
        <div class="error-message">
            <h2>⚠️ Error</h2>
            <p>${message}</p>
        </div>
    `;
}

/**
 * Optional: Add syntax highlighting to code blocks
 * This is a placeholder for future enhancement
 */
function highlightCodeBlocks() {
    // If you want to add syntax highlighting, you can use a library like Prism.js or highlight.js
    // For now, code blocks will use basic monospace styling from CSS
    const codeBlocks = document.querySelectorAll('pre code');

    codeBlocks.forEach(block => {
        // Add a class for styling
        block.parentElement.classList.add('code-block');
    });
}

/**
 * Optional: Add search functionality (future enhancement)
 */
function searchDocs(query) {
    // TODO: Implement search across all documentation
    console.log('Search functionality not yet implemented:', query);
}
