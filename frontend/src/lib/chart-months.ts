/** Every calendar month key between two ISO dates, inclusive. */
export function monthsInRange(start: string, end: string): string[] {
  const [startYear, startMonth] = start.split("-").map(Number)
  const [endYear, endMonth] = end.split("-").map(Number)
  if (!startYear || !startMonth || !endYear || !endMonth) return []
  const keys: string[] = []
  let index = startYear * 12 + (startMonth - 1)
  const last = endYear * 12 + (endMonth - 1)
  while (index <= last) {
    const year = Math.floor(index / 12)
    const month = (index % 12) + 1
    keys.push(`${year}-${String(month).padStart(2, "0")}`)
    index += 1
  }
  return keys
}
