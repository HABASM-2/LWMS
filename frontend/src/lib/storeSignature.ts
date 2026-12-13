export const SIGNATURE_FILE_TYPES = 'image/png,image/jpeg'
const MAX_IMAGE_BYTES = 512 * 1024

export async function encodeImage(file: FormDataEntryValue | null, label: string) {
  if (!(file instanceof File) || !file.size || file.size > MAX_IMAGE_BYTES ||
      !['image/png', 'image/jpeg'].includes(file.type)) {
    throw new Error(`Choose a PNG or JPEG for the ${label} (up to 512 KB).`)
  }
  const image = await createImageBitmap(file).catch(() => {
    throw new Error(`The ${label} image could not be opened.`)
  })
  image.close()
  return readFileBase64(file)
}

export async function readFileBase64(file: Blob) {
  const dataUrl = await new Promise<string>((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result))
    reader.onerror = () => reject(new Error('Could not read the selected file.'))
    reader.readAsDataURL(file)
  })
  return dataUrl.split(',')[1]
}

export async function encodeOptionalSignature(file: FormDataEntryValue | null) {
  if (!(file instanceof File) || !file.name) return undefined
  return encodeImage(file, 'signature')
}

export async function prepareAuthorizationImage(file: FormDataEntryValue | null, label: string) {
  if (!(file instanceof File) || !file.name) return undefined
  const type = file.type === 'image/png' || /\.png$/i.test(file.name) ? 'image/png'
    : file.type === 'image/jpeg' || /\.jpe?g$/i.test(file.name) ? 'image/jpeg' : null
  if (!type || !file.size || file.size > 15 * 1024 * 1024) {
    throw new Error(`Choose a PNG or JPEG for the ${label} (up to 15 MB).`)
  }
  const url = URL.createObjectURL(file)
  try {
    const image = new Image()
    image.src = url
    await image.decode().catch(() => {
      throw new Error(`The ${label} image could not be opened.`)
    })
    const canvas = document.createElement('canvas')
    const context = canvas.getContext('2d')
    if (!context) throw new Error(`Could not prepare the ${label} image.`)
    let scale = Math.min(1, 1400 / Math.max(image.naturalWidth, image.naturalHeight))
    for (let attempt = 0; attempt < 6; attempt++) {
      canvas.width = Math.max(1, Math.round(image.naturalWidth * scale))
      canvas.height = Math.max(1, Math.round(image.naturalHeight * scale))
      context.drawImage(image, 0, 0, canvas.width, canvas.height)
      const output = await new Promise<Blob | null>(resolve => canvas.toBlob(resolve, type, .9))
      if (output && output.size > 0 && output.size <= MAX_IMAGE_BYTES) return readFileBase64(output)
      scale *= .75
    }
    throw new Error(`The ${label} image could not be made small enough. Try a cropped image.`)
  } finally {
    URL.revokeObjectURL(url)
  }
}
