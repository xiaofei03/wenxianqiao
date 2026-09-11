/* Personal-library bridge. No source code execution, remote fetching or deletion. */
var Zotero;
var bridgeToken;
var sequence = Promise.resolve();
var endpoint = '/wenxianqiao/v1';
var appRoot;

function normalizeDOI(value) {
    return String(value || '').trim().replace(/^https?:\/\/(?:dx\.)?doi\.org\//i, '').toLowerCase();
}
function fail(reason) { throw new Error(reason); }
function checkedFile(path) {
    let file = Zotero.File.pathToFile(path);
    // Refuse symlinks at every level, including the app's storage root.
    for (let part = file; part; part = part.parent) {
        if (part.isSymlink()) fail('zotero_attachment_conflict');
    }
    file.normalize();
    if (!file.path.startsWith(appRoot + '/library-staging/') || !file.isFile()
        || file.fileSize < 1000 || file.fileSize > 100 * 1024 * 1024
        || !file.leafName.endsWith('.pdf')) fail('zotero_attachment_conflict');
    return file;
}
function digestFile(file) {
    const stream = Components.classes['@mozilla.org/network/file-input-stream;1']
        .createInstance(Components.interfaces.nsIFileInputStream);
    stream.init(file, 0x01, 0, 0);
    try {
        const hash = Components.classes['@mozilla.org/security/hash;1']
            .createInstance(Components.interfaces.nsICryptoHash);
        hash.init(hash.SHA256);
        hash.updateFromStream(stream, 0xffffffff);
        return Array.from(hash.finish(false), c => c.charCodeAt(0).toString(16).padStart(2, '0')).join('');
    } finally { stream.close(); }
}
async function execute(data) {
    if (!['probe', 'ensure', 'attach'].includes(data.action)) fail('zotero_extension_required');
    const libraryID = Zotero.Libraries.userLibraryID;
    const collection = await Zotero.Collections.getByLibraryAndKeyAsync(libraryID, data.collection);
    if (!collection || collection.deleted || !collection.isEditable()) fail('zotero_collection_changed');
    if (data.action === 'probe') return {version: '0.2.0', zotero_version: Zotero.version, library_id: libraryID, instance:Zotero.DataDirectory.dir};
    const meta = data.metadata || {};
    const doi = normalizeDOI(meta.doi);
    if (!/^10\.\d{4,9}\/\S+$/.test(doi) || doi.length > 512
        || typeof meta.title !== 'string' || !meta.title.trim() || meta.title.length > 2000) fail('zotero_item_changed');
    let item;
    if (data.item_key) {
        item = await Zotero.Items.getByLibraryAndKeyAsync(libraryID, data.item_key);
        if (!item || item.deleted || normalizeDOI(item.getField('DOI')) !== doi) fail('zotero_item_changed');
    } else {
        let search = new Zotero.Search();
        search.libraryID = libraryID;
        search.addCondition('DOI', 'contains', doi);
        let matches = (await Zotero.Items.getAsync(await search.search()))
            .filter(i => i.isRegularItem() && !i.deleted && normalizeDOI(i.getField('DOI')) === doi);
        if (matches.length > 1) fail('zotero_duplicates_review');
        item = matches[0];
    }
    if (!item) {
        if (data.action !== 'ensure') fail('zotero_item_changed');
        item = new Zotero.Item('journalArticle');
        item.libraryID = libraryID;
        item.setField('title', meta.title);
        item.setField('DOI', doi);
        item.setField('url', 'https://doi.org/' + doi);
        item.setField('publicationTitle', String(meta.journal || '').slice(0, 1000));
        item.setField('date', String(meta.year || ''));
        const creators = (meta.creators || (meta.authors || []).map(a => ({lastName:a, creatorType:'author'}))).slice(0, 100);
        item.setCreators(creators);
        item.addTag('文献桥：等待全文');
    }
    if (!item.isRegularItem() || !item.isEditable()) fail('zotero_item_changed');
    item.addToCollection(collection.id);
    await item.saveTx();
    if (data.action === 'ensure') return {item_key:item.key, library_id:libraryID};
    const source = checkedFile(data.path);
    if (!/^[0-9a-f]{64}$/.test(data.sha256) || digestFile(source) !== data.sha256) fail('zotero_attachment_conflict');
    let attachment;
    for (const id of item.getAttachments()) {
        const child = await Zotero.Items.getAsync(id);
        if (child.attachmentContentType !== 'application/pdf' || !child.isImportedAttachment()) continue;
        const path = await child.getFilePathAsync();
        if (path && digestFile(Zotero.File.pathToFile(path)) === data.sha256) { attachment = child; break; }
    }
    if (!attachment) {
        attachment = await Zotero.Attachments.importFromFile({file:source, parentItemID:item.id,
            contentType:'application/pdf', title:'Full Text PDF'});
    }
    item.removeTag('文献桥：等待全文');
    await item.saveTx();
    return {item_key:item.key, attachment_key:attachment.key};
}
async function startup({ id, version, rootURI }) {
    Zotero = ChromeUtils.importESModule('chrome://zotero/content/zotero.mjs').Zotero;
    await Zotero.initializationPromise;
    appRoot = PathUtils.join(Services.dirsvc.get('Home', Components.interfaces.nsIFile).path,
        'Library', 'Application Support', 'AbleSci Helper');
    await IOUtils.makeDirectory(appRoot, {permissions:0o700, ignoreExisting:true});
    const tokenPath = PathUtils.join(appRoot, 'zotero-bridge.token');
    try { bridgeToken = (await IOUtils.readUTF8(tokenPath)).trim(); } catch (_) {}
    if (!bridgeToken || !/^[0-9a-f]{64}$/.test(bridgeToken)) {
        const uuid = () => Services.uuid.generateUUID().toString().replace(/[^0-9a-f]/g, '');
        bridgeToken = uuid() + uuid();
        await IOUtils.writeUTF8(tokenPath, bridgeToken, {mode:'overwrite', permissions:0o600});
    }
    await IOUtils.setPermissions(tokenPath, 0o600);
    Zotero.Server.Endpoints[endpoint] = function () {};
    Zotero.Server.Endpoints[endpoint].prototype = {
        supportedMethods:['POST'], supportedDataTypes:['application/json'], permitBookmarklet:false,
        async init({headers, data}) {
            if ('origin' in headers || headers['x-wenxianqiao-token'] !== bridgeToken
                || !data || JSON.stringify(data).length > 20000) return [403,'application/json','{"error":"zotero_extension_required"}'];
            const pending = sequence.then(() => execute(data));
            sequence = pending.catch(() => {});
            try { return [200, 'application/json', JSON.stringify(await pending)]; }
            catch (e) {
                const reason = /^zotero_[a-z_]+$/.test(e.message) ? e.message : 'zotero_import_pending';
                return [200, 'application/json', JSON.stringify({error:reason})];
            }
        }
    };
}
function shutdown() { if (Zotero) delete Zotero.Server.Endpoints[endpoint]; bridgeToken = null; }
function install() {}
function uninstall() {}
