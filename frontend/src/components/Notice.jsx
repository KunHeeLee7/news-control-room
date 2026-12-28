// 상황 안내. actions는 { 버튼 이름: 누르면 할 일 }
export default function Notice({ actions = {}, children }) {
  return (
    <div className="notice" role="status">
      <p>{children}</p>
      <div className="acts">
        {Object.entries(actions).map(([name, onClick]) => (
          <button key={name} type="button" onClick={onClick}>
            {name}
          </button>
        ))}
      </div>
    </div>
  )
}
