import './styles.css'

export const metadata = {title: 'HUSTATION CSR'}
export const dynamic = 'force-dynamic'

export default function RootLayout({children}) {
  return (
    <html lang="ko">
      <body>
        <a className="skip" href="#main">본문으로 이동</a>
        {children}
      </body>
    </html>
  )
}
