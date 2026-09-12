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
function bibliographyType(meta) {
    const doi=normalizeDOI(meta.doi);
    if (/^10\.3386\/w\d+$/.test(doi)) return 'report';
    if (/^10\.48550\/arxiv\./.test(doi) || /^10\.2139\/ssrn\./.test(doi)
        || ['preprint','posted-content'].includes(meta.resource_type)) return 'preprint';
    if (meta.resource_type === 'report') return 'report';
    return 'journalArticle';
}
function fillBibliography(item, meta, created, repair) {
    const wanted=bibliographyType(meta);
    // Repair only a legacy generic shell, not a user's populated journal record.
    if (repair && wanted !== 'journalArticle' && item.itemTypeID === Zotero.ItemTypes.getID('journalArticle')
        && item.getField('title') === meta.title
        && ['publicationTitle','volume','issue','pages'].every(k=>!item.getField(k))) {
        item.setType(Zotero.ItemTypes.getID(wanted));
    }
    const type=Zotero.ItemTypes.getName(item.itemTypeID);
    const fields={title:meta.title, DOI:normalizeDOI(meta.doi), url:'https://doi.org/'+normalizeDOI(meta.doi),
        date:meta.date || meta.year, ISSN:meta.issn};
    if (type === 'journalArticle') Object.assign(fields,{publicationTitle:meta.journal,volume:meta.volume,
        issue:meta.issue,pages:meta.page_range || meta.article_number});
    if (type === 'report') {
        Object.assign(fields,{institution:meta.publisher,pages:meta.page_range});
        const nber=/^10\.3386\/w(\d+)$/.exec(normalizeDOI(meta.doi));
        if (nber) Object.assign(fields,{reportNumber:nber[1],reportType:'Working Paper'});
    }
    if (type === 'preprint') {
        fields.repository=meta.publisher;
        const archive=/^(?:10\.48550\/arxiv\.|10\.2139\/ssrn\.)(.+)$/.exec(normalizeDOI(meta.doi));
        if (archive) fields.archiveID=archive[1];
    }
    for (const [key,value] of Object.entries(fields)) {
        if (value == null || !String(value).trim() || !Zotero.ItemFields.isValidForType(key,item.itemTypeID)) continue;
        if (!item.getField(key)) item.setField(key,String(value).slice(0,2000));
    }
    if (!item.getCreators().length) {
        const source=Array.isArray(meta.creators) && meta.creators.length ? meta.creators
            : (meta.authors || []).map(name=>({lastName:name,creatorType:'author'}));
        const creators=source.filter(c=>c && (c.lastName || c.name)).slice(0,100).map(c=>({
            creatorType:'author',firstName:String(c.firstName || '').slice(0,300),
            lastName:String(c.lastName || c.name).slice(0,300),fieldMode:c.name ? 1 : 0}));
        if (creators.length) item.setCreators(creators);
    }
}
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
    if (!['probe', 'ensure', 'attach', 'repair'].includes(data.action)) fail('zotero_extension_required');
    const libraryID = Zotero.Libraries.userLibraryID;
    const collection = await Zotero.Collections.getByLibraryAndKeyAsync(libraryID, data.collection);
    if (!collection || collection.deleted || !collection.isEditable()) fail('zotero_collection_changed');
    if (data.action === 'probe') return {version: '0.2.3', metadata_schema:2, zotero_version: Zotero.version, library_id: libraryID, instance:Zotero.DataDirectory.dir};
    if (data.action === 'repair' && !data.item_key) fail('zotero_item_changed');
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
    const created=!item;
    if (!item) {
        if (data.action !== 'ensure') fail('zotero_item_changed');
        item = new Zotero.Item(bibliographyType(meta));
        item.libraryID = libraryID;
        item.addTag('文献桥：等待全文');
    }
    if (!item.isRegularItem() || !item.isEditable()) fail('zotero_item_changed');
    fillBibliography(item,meta,created,data.action === 'repair');
    item.addToCollection(collection.id);
    await item.saveTx();
    if (data.action === 'ensure' || data.action === 'repair') return {item_key:item.key, library_id:libraryID,metadata_schema:2};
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
