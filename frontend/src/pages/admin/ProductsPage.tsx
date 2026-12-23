import { useEffect, useRef, useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import {
  Plus, AlertTriangle, PackagePlus, Package, ImagePlus, Trash2, Pencil,
  Archive, ArchiveRestore,
} from 'lucide-react'
import {
  getProducts, createProduct, updateProduct, addProductMovement,
  setProductImage, deleteProductImage, mediaUrl,
} from '@/services/api'
import type { Product } from '@/types'
import { useAuthStore } from '@/store/authStore'
import Sheet from '@/components/ui/Sheet'
import { PageHeader, EmptyState, NonCaricato, SkeletonList, Segmented } from '@/components/ui'
import clsx from 'clsx'

export default function ProductsPage() {
  const qc = useQueryClient()
  const isAdmin = useAuthStore(s => s.user?.role === 'admin')
  const [showCreate, setShowCreate] = useState(false)
  const [editProduct, setEditProduct] = useState<Product | null>(null)
  const [movementProduct, setMovementProduct] = useState<Product | null>(null)
  /** Il prodotto è stato creato, la foto no. */
  const [fotoRifiutata, setFotoRifiutata] = useState<unknown>(null)
  const [photoProduct, setPhotoProduct] = useState<Product | null>(null)

  // «Archiviati» esiste perché senza non si potrebbe archiviare: un prodotto
  // fuori catalogo sparirebbe da ogni schermata, e toglierlo sarebbe una
  // scelta senza ritorno.
  const [vista, setVista] = useState<'catalogo' | 'archivio'>('catalogo')
  const elenco = useQuery({
    queryKey: ['products', vista],
    queryFn: () => getProducts({ active_only: vista === 'catalogo' }),
  })
  const { data, isLoading } = elenco
  const inv = () => qc.invalidateQueries({ queryKey: ['products'] })

  const createMut = useMutation({
    // A photo chosen while creating cannot be uploaded until the product has an
    // id, so it goes up as a second call. The product is already saved by then:
    // if the image fails the form moves on to editing it, or a second «Salva»
    // would create it again, stock included.
    mutationFn: async ({ photo, ...data }: Partial<Product> & { photo?: File | null }) => {
      const created = await createProduct(data)
      if (!photo) return { created, erroreFoto: null }
      try {
        await setProductImage(created.id, photo)
        return { created, erroreFoto: null }
      } catch (e) {
        return { created, erroreFoto: e }
      }
    },
    onSuccess: ({ created, erroreFoto }) => {
      inv()
      setShowCreate(false)
      if (erroreFoto) { setFotoRifiutata(erroreFoto); setEditProduct(created) }
    },
  })
  // Stessa forma della creazione, per lo stesso motivo: la foto è una seconda
  // chiamata, e se fallisce le modifiche ai campi sono già salvate.
  const updateMut = useMutation({
    mutationFn: async ({ id, photo, ...data }: Partial<Product> & { id: number; photo?: File | null }) => {
      const saved = await updateProduct(id, data)
      if (photo) await setProductImage(id, photo)
      return saved
    },
    onMutate: () => setFotoRifiutata(null),
    // Anche se la foto non passa, i campi sono già cambiati.
    onSettled: inv,
    onSuccess: () => setEditProduct(null),
  })
  const moveMut = useMutation({
    mutationFn: addProductMovement,
    onSuccess: () => { inv(); setMovementProduct(null) },
  })

  // Il backend con `active_only=false` risponde con **tutto**, non con i soli
  // archiviati: qui si tiene la metà che interessa alla vista aperta.
  const archivio = vista === 'archivio'
  const products = (data?.items ?? []).filter(p => p.is_active !== archivio)
  // Solo il catalogo: un prodotto fuori produzione a zero pezzi non è una
  // scorta da riordinare, è un prodotto che non si vende più.
  const lowStock = archivio ? [] : products.filter(p => p.quantity <= p.min_quantity)

  return (
    <div className="space-y-5">
      <PageHeader
        title="Prodotti"
        subtitle={
          products.length
            ? archivio
              ? `${products.length} archiviat${products.length > 1 ? 'i' : 'o'}`
              : `${products.length} a magazzino`
            : undefined
        }
        action={
          <button onClick={() => setShowCreate(true)} className="btn-primary">
            <Plus className="w-4 h-4" /> Nuovo prodotto
          </button>
        }
      />

      {isAdmin && (
        <Segmented
          options={[
            { value: 'catalogo', label: 'In catalogo' },
            { value: 'archivio', label: 'Archiviati' },
          ]}
          value={vista}
          onChange={setVista}
        />
      )}

      {lowStock.length > 0 && (
        <div className="flex items-start gap-2.5 border-l-2 border-danger bg-danger/[0.08] px-4 py-3">
          <AlertTriangle className="w-4 h-4 text-danger shrink-0 mt-0.5" />
          <div className="min-w-0">
            <p className="text-[13px] font-semibold text-danger tabular-nums">
              {lowStock.length} prodott{lowStock.length > 1 ? 'i' : 'o'} sotto scorta
            </p>
            <p className="text-[13px] text-muted-foreground mt-0.5">
              {lowStock.map(p => p.name).join(', ')}
            </p>
          </div>
        </div>
      )}

      {isLoading ? (
        <SkeletonList rows={4} />
      ) : !data ? (
        <NonCaricato query={elenco} />
      ) : products.length === 0 ? (
        <div className="panel">
          <EmptyState
            icon={Package}
            title={archivio ? 'Nessun prodotto archiviato' : 'Magazzino vuoto'}
            description={
              archivio
                ? 'I prodotti tolti dal catalogo finiscono qui, e da qui si rimettono dentro.'
                : 'Aggiungi i prodotti che rivendi o usi in salone.'
            }
            action={
              !archivio && (
                <button onClick={() => setShowCreate(true)} className="btn-primary">
                  <Plus className="w-4 h-4" /> Nuovo prodotto
                </button>
              )
            }
          />
        </div>
      ) : (
        /* The stock read as a ledger: figures right-aligned so a shelf can be
           checked by running down one column. On a phone the table has to fit
           375 px without scrolling sideways — it did not, and the price column
           sat off-screen: the category column and the thumbnail drop, the
           cells tighten and the two buttons stack. */
        <div className="panel table-scroll">
          <table
            className={clsx(
              'ledger [&_tbody_tr:last-child_td]:border-b-0',
              // `tbody td` / `thead th`, not bare `td`: `.ledger tbody td` sets
              // the padding, and a less specific selector silently loses to it.
              'max-sm:[&_tbody_td]:px-1.5 max-sm:[&_thead_th]:px-1.5 max-sm:[&_thead_th]:tracking-[0.04em]',
            )}
          >
            <thead>
              <tr>
                <th className="w-px hidden sm:table-cell" />
                <th>Prodotto</th>
                <th className="hidden sm:table-cell">Categoria</th>
                <th className="num">Giacenza</th>
                <th className="num">Prezzo</th>
                <th className="w-px" />
              </tr>
            </thead>
            <tbody>
              {products.map(p => {
                const low = p.quantity <= p.min_quantity
                return (
                  <tr key={p.id}>
                    <td className="w-px hidden sm:table-cell">
                      <Thumbnail
                        product={p}
                        onClick={isAdmin ? () => setPhotoProduct(p) : undefined}
                      />
                    </td>
                    <td>
                      <div className="flex items-baseline gap-2.5">
                        <span>{p.name}</span>
                        {low && (
                          <span className="status-badge status-rejected shrink-0">sotto scorta</span>
                        )}
                      </div>
                      {p.description && (
                        <p className="text-[13px] text-ink-3 line-clamp-1 mt-0.5">{p.description}</p>
                      )}
                      <span className="kicker sm:hidden mt-1">{p.category}</span>
                      {/* Fuori dal kicker: quello è maiuscolo e spaziato,
                          giusto per una parola di categoria e illeggibile su
                          un nome di fornitore lungo. */}
                      {p.supplier && (
                        <span className="block sm:hidden text-[11px] text-ink-3">
                          {p.supplier}
                        </span>
                      )}
                    </td>
                    <td className="hidden sm:table-cell text-muted-foreground">
                      {p.category}
                      {/* Il fornitore sta qui e non in una colonna sua: serve
                          quando un prodotto è finito e va riordinato, cioè si
                          legge una riga alla volta, non si scorre in colonna. */}
                      {p.supplier && (
                        <span className="block text-[11px] text-ink-3">{p.supplier}</span>
                      )}
                    </td>
                    <td className="num whitespace-nowrap">
                      <span className={clsx('amount', low && 'text-danger')}>{p.quantity}</span>
                      <span className={clsx('text-[13px]', low ? 'text-danger' : 'text-ink-3')}> pz</span>
                      <span className="block text-[11px] text-ink-3 tabular-nums">
                        min {p.min_quantity}
                      </span>
                    </td>
                    <td className="num whitespace-nowrap">
                      <span className="amount">€{p.sale_price.toFixed(2)}</span>
                      {/* Su telefono no: è la riga più larga della tabella, e il
                          prezzo d'acquisto resta nella scheda del prodotto. */}
                      <span className="hidden sm:block text-[11px] text-ink-3 tabular-nums">
                        acquisto €{p.purchase_price.toFixed(2)}
                      </span>
                    </td>
                    <td className="w-px">
                      <div className="flex flex-col sm:flex-row items-center gap-1">
                        <button
                          onClick={() => setMovementProduct(p)}
                          className="btn-icon hover:text-primary"
                          title="Carico / scarico"
                          aria-label={`Movimento magazzino per ${p.name}`}
                        >
                          <PackagePlus className="w-[18px] h-[18px]" />
                        </button>
                        {isAdmin && (
                          <button
                            onClick={() => setEditProduct(p)}
                            className="btn-icon hover:text-primary"
                            title="Modifica"
                            aria-label={`Modifica ${p.name}`}
                          >
                            <Pencil className="w-[18px] h-[18px]" />
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}

      {showCreate && (
        <ProductFormModal
          onClose={() => { setShowCreate(false); createMut.reset() }}
          onSave={(d) => createMut.mutate(d)}
          loading={createMut.isPending}
          error={createMut.error}
        />
      )}

      {editProduct && (
        <ProductFormModal
          product={editProduct}
          onClose={() => { setEditProduct(null); setFotoRifiutata(null); updateMut.reset() }}
          onSave={(d) => updateMut.mutate({ ...d, id: editProduct.id })}
          loading={updateMut.isPending}
          error={updateMut.error}
          avviso={fotoRifiutata != null && !updateMut.isError
            ? `Il prodotto è stato creato, la foto no: ${readError(fotoRifiutata)} Scegline un'altra, o chiudi così.`
            : undefined}
          onToggleActive={() => updateMut.mutate({
            id: editProduct.id, is_active: !editProduct.is_active,
          })}
        />
      )}

      {movementProduct && (
        <MovementModal
          product={movementProduct}
          onClose={() => { setMovementProduct(null); moveMut.reset() }}
          onSave={(d) => moveMut.mutate(d)}
          loading={moveMut.isPending}
          error={moveMut.error}
        />
      )}

      {photoProduct && (
        <PhotoModal
          product={photoProduct}
          onClose={() => setPhotoProduct(null)}
          onDone={inv}
        />
      )}
    </div>
  )
}

/** The photo in the register: a ruled box, never a floating image. Products
    without one keep the same footprint so the column stays a column. */
function Thumbnail({ product, onClick }: { product: Product; onClick?: () => void }) {
  const inner = product.photo_url ? (
    <img
      src={mediaUrl(product.photo_url)}
      alt=""
      loading="lazy"
      className="w-full h-full object-cover"
    />
  ) : (
    <Package className="w-4 h-4 text-ink-3" />
  )

  const box = 'w-11 h-11 border border-border bg-band flex items-center justify-center overflow-hidden shrink-0'

  if (!onClick) return <div className={box}>{inner}</div>
  return (
    <button
      type="button"
      onClick={onClick}
      className={clsx(box, 'hover:border-primary transition-colors')}
      title={product.photo_url ? 'Cambia foto' : 'Aggiungi foto'}
      aria-label={`${product.photo_url ? 'Cambia' : 'Aggiungi'} foto di ${product.name}`}
    >
      {inner}
    </button>
  )
}

/** Add, replace or remove the photo of a product that already exists. */
function PhotoModal({ product, onClose, onDone }: {
  product: Product
  onClose: () => void
  onDone: () => void
}) {
  const [file, setFile] = useState<File | null>(null)
  const [error, setError] = useState<string | null>(null)
  const preview = useObjectUrl(file)

  const upload = useMutation({
    mutationFn: () => setProductImage(product.id, file as File),
    onSuccess: () => { onDone(); onClose() },
    onError: (e: any) => setError(readError(e)),
  })
  const remove = useMutation({
    mutationFn: () => deleteProductImage(product.id),
    onSuccess: () => { onDone(); onClose() },
    onError: (e: any) => setError(readError(e)),
  })

  const busy = upload.isPending || remove.isPending
  // `preview` è un `blob:` locale e passa intatto; `photo_url` viene dal server
  // e ha bisogno dell'origine davanti.
  const shown = preview ?? mediaUrl(product.photo_url)

  return (
    <Sheet
      onClose={onClose}
      title={product.photo_url ? 'Cambia foto' : 'Aggiungi foto'}
      description={product.name}
      size="sm"
      footer={
        <>
          <button type="button" onClick={onClose} className="btn-secondary btn-sm">Annulla</button>
          <button
            type="button"
            onClick={() => upload.mutate()}
            disabled={!file || busy}
            className="btn-primary btn-sm"
          >
            {upload.isPending ? 'Caricamento...' : 'Salva foto'}
          </button>
        </>
      }
    >
      <div className="space-y-4">
        <div className="border border-border bg-band aspect-[4/3] flex items-center justify-center overflow-hidden">
          {shown ? (
            <img src={shown} alt="" className="w-full h-full object-contain" />
          ) : (
            <span className="note">Nessuna foto</span>
          )}
        </div>

        <label className="btn-secondary btn-sm w-full cursor-pointer">
          <ImagePlus className="w-4 h-4" />
          {file ? file.name : 'Scegli un file'}
          <input
            type="file"
            className="sr-only"
            accept="image/jpeg,image/png,image/webp"
            onChange={e => { setError(null); setFile(e.target.files?.[0] ?? null) }}
          />
        </label>

        <p className="text-xs text-muted-foreground">
          JPEG, PNG o WebP. Puoi caricare la foto così come esce dal telefono:
          viene rimpicciolita dal server.
        </p>

        {error && <p className="text-[13px] text-danger">{error}</p>}

        {product.photo_url && (
          <button
            type="button"
            onClick={() => remove.mutate()}
            disabled={busy}
            className="btn-danger-outline btn-sm w-full"
          >
            <Trash2 className="w-3.5 h-3.5" />
            {remove.isPending ? 'Rimozione...' : 'Rimuovi foto'}
          </button>
        )}
      </div>
    </Sheet>
  )
}

/** A local preview of a picked file, revoked when it is replaced or the sheet
    closes — an object URL pins the whole file in memory until it is. */
function useObjectUrl(file: File | null): string | null {
  const [url, setUrl] = useState<string | null>(null)
  useEffect(() => {
    if (!file) { setUrl(null); return }
    const next = URL.createObjectURL(file)
    setUrl(next)
    return () => URL.revokeObjectURL(next)
  }, [file])
  return url
}

function readError(e: any): string {
  const detail = e?.response?.data?.detail
  if (typeof detail === 'string') return detail
  // Quando è la validazione a rifiutare, FastAPI risponde con una lista di
  // oggetti invece che con una stringa: darla a React così com'è fa esplodere
  // il render, quindi si tengono solo i messaggi.
  if (Array.isArray(detail)) {
    const msg = detail.map((d: any) => d?.msg).filter(Boolean).join(' · ')
    if (msg) return msg
  }
  return 'Operazione non riuscita. Riprova.'
}

/** Lo stesso foglio serve a creare e a modificare.
 *
 *  Sono lo stesso modulo con due differenze sole, e tenerli separati avrebbe
 *  voluto dire ricordarsi di aggiungere ogni campo nuovo in due punti.
 *
 *  La differenza vera è la giacenza: in creazione è il conteggio di partenza,
 *  in modifica sparisce. Sovrascriverla da qui farebbe cambiare i pezzi a
 *  magazzino senza lasciare una riga in `product_movements` che dica perché —
 *  la strada per farlo è carico/scarico, che invece la lascia. */
function ProductFormModal({ product, onClose, onSave, loading, error, avviso, onToggleActive }: {
  product?: Product
  onClose: () => void
  onSave: (d: Partial<Product> & { photo?: File | null }) => void
  loading: boolean
  error?: unknown
  avviso?: string
  onToggleActive?: () => void
}) {
  const modifica = product !== undefined
  const [form, setForm] = useState({
    name: product?.name ?? '',
    description: product?.description ?? '',
    supplier: product?.supplier ?? '',
    purchase_price: product?.purchase_price ?? 0,
    sale_price: product?.sale_price ?? 0,
    category: product?.category ?? 'Shampoo',
    quantity: product?.quantity ?? 0,
    min_quantity: product?.min_quantity ?? 2,
  })
  const [photo, setPhoto] = useState<File | null>(null)
  const preview = useObjectUrl(photo)

  const submit = () => {
    // I due testi liberi vanno a `null` quando sono vuoti, non a stringa
    // vuota: la lista li mostra solo se ci sono, e `''` sarebbe un valore che
    // occupa spazio senza dire niente.
    const { quantity, description, supplier, ...rest } = form
    const comuni = {
      ...rest,
      description: description.trim() || null,
      supplier: supplier.trim() || null,
      photo,
    }
    onSave(modifica ? comuni : { ...comuni, quantity })
  }

  return (
    <Sheet
      onClose={onClose}
      title={modifica ? 'Modifica prodotto' : 'Nuovo prodotto'}
      description={modifica ? product.name : undefined}
      footer={
        <>
          <button type="button" onClick={onClose} className="btn-secondary btn-sm">Annulla</button>
          <button type="submit" form="product-form" disabled={loading} className="btn-primary btn-sm">
            {loading ? 'Salvataggio...' : 'Salva'}
          </button>
        </>
      }
    >
      <form
        id="product-form"
        onSubmit={(e) => { e.preventDefault(); submit() }}
        className="space-y-4"
      >
        {/* Optional and first: on a phone the picture is usually already in the
            camera roll, and picking it before typing prices is the natural order. */}
        <div className="flex items-center gap-3">
          <div className="w-16 h-16 border border-border bg-band flex items-center justify-center overflow-hidden shrink-0">
            {(preview ?? product?.photo_url)
              ? <img src={preview ?? mediaUrl(product?.photo_url)} alt="" className="w-full h-full object-cover" />
              : <Package className="w-5 h-5 text-ink-3" />}
          </div>
          <label className="btn-secondary btn-sm cursor-pointer">
            <ImagePlus className="w-4 h-4" />
            {photo || product?.photo_url ? 'Cambia foto' : 'Foto (facoltativa)'}
            <input
              type="file"
              className="sr-only"
              accept="image/jpeg,image/png,image/webp"
              onChange={e => setPhoto(e.target.files?.[0] ?? null)}
            />
          </label>
        </div>
        <div>
          <label className="label">Nome *</label>
          <input className="input" required value={form.name} onChange={e => setForm({ ...form, name: e.target.value })} />
        </div>
        <div>
          <label className="label">Descrizione</label>
          <textarea
            className="input min-h-[72px] resize-y"
            rows={3}
            placeholder="A cosa serve, per che tipo di capello, come si usa"
            value={form.description}
            onChange={e => setForm({ ...form, description: e.target.value })}
          />
        </div>
        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className="label">Categoria</label>
            <input className="input" value={form.category} onChange={e => setForm({ ...form, category: e.target.value })} />
          </div>
          <div>
            <label className="label">Fornitore</label>
            <input
              className="input"
              placeholder="Chi lo fornisce"
              value={form.supplier}
              onChange={e => setForm({ ...form, supplier: e.target.value })}
            />
          </div>
        </div>
        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className="label">Prezzo acquisto</label>
            <input
              className="input" type="number" inputMode="decimal" step="0.01" min="0"
              value={form.purchase_price}
              onChange={e => setForm({ ...form, purchase_price: Number(e.target.value) })}
            />
          </div>
          <div>
            <label className="label">Prezzo vendita</label>
            <input
              className="input" type="number" inputMode="decimal" step="0.01" min="0"
              value={form.sale_price}
              onChange={e => setForm({ ...form, sale_price: Number(e.target.value) })}
            />
          </div>
        </div>
        <div className="grid grid-cols-2 gap-3">
          {!modifica && (
            <div>
              <label className="label">Quantità iniziale</label>
              <input
                className="input" type="number" inputMode="numeric" min="0"
                value={form.quantity}
                onChange={e => setForm({ ...form, quantity: Number(e.target.value) })}
              />
            </div>
          )}
          <div>
            <label className="label">Scorta minima</label>
            <input
              className="input" type="number" inputMode="numeric" min="0"
              value={form.min_quantity}
              onChange={e => setForm({ ...form, min_quantity: Number(e.target.value) })}
            />
          </div>
        </div>

        {modifica && (
          <p className="text-xs text-muted-foreground">
            La giacenza ({product.quantity} pz) si cambia con carico o scarico,
            così resta scritto perché è cambiata.
          </p>
        )}

        {avviso && <p role="alert" className="text-[13px] text-foreground bg-primary/10 px-3 py-2.5">{avviso}</p>}
        {error != null && <p className="text-[13px] text-danger">{readError(error)}</p>}
      </form>

      {/* Archiviare e non cancellare: i movimenti di magazzino e le vendite
          passate puntano a questo prodotto, e toglierlo dal database
          lascerebbe quello storico a parlare di un articolo che non c'è più. */}
      {modifica && onToggleActive && (
        <div className="mt-4 border-t border-rule pt-4">
          <button
            type="button"
            onClick={onToggleActive}
            disabled={loading}
            className={product.is_active ? 'btn-danger-outline btn-sm w-full' : 'btn-secondary btn-sm w-full'}
          >
            {product.is_active ? (
              <><Archive className="w-3.5 h-3.5" /> Togli dal catalogo</>
            ) : (
              <><ArchiveRestore className="w-3.5 h-3.5" /> Rimetti in catalogo</>
            )}
          </button>
          <p className="text-xs text-muted-foreground mt-2">
            {product.is_active
              ? 'Sparisce dal magazzino e dagli avvisi di scorta. Lo storico resta, e si può rimettere dentro quando vuoi.'
              : 'Torna nel magazzino e negli avvisi di scorta.'}
          </p>
        </div>
      )}
    </Sheet>
  )
}

const MOVEMENT_TYPES = [
  { value: 'carico', label: 'Carico' },
  { value: 'scarico', label: 'Scarico' },
  { value: 'vendita', label: 'Vendita' },
]

function MovementModal({ product, onClose, onSave, loading, error }: {
  product: Product
  onClose: () => void
  onSave: (d: { product_id: number; type: string; quantity: number; notes?: string }) => void
  loading: boolean
  error?: unknown
}) {
  const [form, setForm] = useState({ type: 'carico', quantity: 1, notes: '' })

  return (
    <Sheet
      onClose={onClose}
      title="Movimento magazzino"
      description={`${product.name} · ${product.quantity} pz disponibili`}
      size="sm"
      footer={
        <>
          <button type="button" onClick={onClose} className="btn-secondary btn-sm">Annulla</button>
          <button type="submit" form="movement-form" disabled={loading} className="btn-primary btn-sm">
            {loading ? 'Salvataggio...' : 'Salva'}
          </button>
        </>
      }
    >
      <form
        id="movement-form"
        onSubmit={(e) => {
          e.preventDefault()
          onSave({
            product_id: product.id,
            type: form.type,
            quantity: Number(form.quantity),
            notes: form.notes || undefined,
          })
        }}
        className="space-y-4"
      >
        <div>
          <label className="label">Tipo</label>
          {/* Three big tap targets beat a native select on a phone. */}
          <div className="grid grid-cols-3 gap-2">
            {MOVEMENT_TYPES.map(t => (
              <button
                key={t.value}
                type="button"
                onClick={() => setForm({ ...form, type: t.value })}
                className={clsx(
                  'min-h-touch border font-heading text-[12px] uppercase tracking-[0.1em] transition-colors',
                  form.type === t.value
                    ? 'border-primary bg-primary/10 text-primary'
                    : 'border-border bg-surface text-muted-foreground hover:bg-foreground/[0.05]'
                )}
              >
                {t.label}
              </button>
            ))}
          </div>
        </div>
        <div>
          <label className="label">Quantità</label>
          <input
            className="input" type="number" inputMode="numeric" min="1"
            value={form.quantity}
            onChange={e => setForm({ ...form, quantity: Number(e.target.value) })}
          />
        </div>
        <div>
          <label className="label">Note</label>
          <input
            className="input"
            value={form.notes}
            onChange={e => setForm({ ...form, notes: e.target.value })}
          />
        </div>
        {error != null && <p className="text-[13px] text-danger">{readError(error)}</p>}
      </form>
    </Sheet>
  )
}
